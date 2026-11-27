"""One-shot music supervisor for independently provisioned local runtimes.

A completed result is published once under its job UUID after WAV validation.
Crashes between file publication and SQLite commit can leave an orphan; this
module never overwrites it or silently retries. Recovery requires reconciliation.
"""
from dataclasses import dataclass
from hashlib import sha256
import os
from contextlib import nullcontext
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from newsrs.job_queue import JobConflict, JobQueue, LeaseLost
from newsrs import acestep_worker
from newsrs.music_encoding import AudioFormat, audio_name, encode_flac
from newsrs.yue_worker import (MAX_WAV_BYTES, SandboxExitUnconfirmed, WorkerError, YueRequest, YueRuntime, inspect_wav_fd,
                               start_verified, verified_files, verify_unchanged)


@dataclass(frozen=True)
class RunOutcome:
    status: str
    job_id: str | None
    staging_retained: bool = False


def _private_dir(parent: Path, name: str) -> Path:
    path = parent / name
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise WorkerError("Soukromá pracovní složka není bezpečně dostupná.")
    return path


def _gpu_free_mib() -> int:
    try:
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=5, check=True)
    except FileNotFoundError:
        # Flatpak runtimes can expose NVML without shipping nvidia-smi. Keep
        # driver calls in a bounded child, just as for the nvidia-smi path.
        result = subprocess.run([sys.executable, '-I', '-S', str(Path(__file__).with_name('gpu_memory.py'))],
                                capture_output=True, text=True, timeout=5, check=True)
    values = result.stdout.splitlines()
    if not values or not values[0].strip().isascii() or not values[0].strip().isdecimal() or len(values[0].strip()) > 12:
        raise WorkerError("Nelze zjistit volnou paměť GPU.")
    return int(values[0].strip())


def _remove_own_final(path: Path, inode: tuple[int, int]) -> None:
    try:
        info = path.lstat()
        if (info.st_dev, info.st_ino) == inode and stat.S_ISREG(info.st_mode):
            path.unlink()
    except FileNotFoundError:
        pass


def _publish(queue: JobQueue, job_id: str, token: str, source: Path, artifacts: Path, *, audio_format: AudioFormat = "wav") -> tuple[Path, tuple[int, int]]:
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    partial = artifacts / f".{job_id}.{token}.partial"
    final = artifacts / audio_name(job_id, audio_format)
    partial_created = False
    try:
        before = os.fstat(source_fd)
        metadata = inspect_wav_fd(source_fd)
        last_beat = time.monotonic()

        def checkpoint():
            nonlocal last_beat
            if time.monotonic() - last_beat >= 5:
                if queue.heartbeat(job_id, token):
                    raise JobConflict("Storno bylo požadováno.")
                last_beat = time.monotonic()

        compression = tempfile.TemporaryFile(dir=artifacts) if audio_format == "flac" else nullcontext()
        with compression as encoded:
            input_fd = source_fd
            if encoded is not None:
                encode_flac(source_fd, encoded.fileno(), metadata["frames"], checkpoint)
                input_fd = encoded.fileno()
            size = os.fstat(input_fd).st_size
            os.lseek(input_fd, 0, os.SEEK_SET)
            out_fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            partial_created = True
            digest = sha256()
            copied = 0
            with os.fdopen(out_fd, "wb") as output:
                while chunk := os.read(input_fd, 1024 * 1024):
                    copied += len(chunk)
                    if copied > MAX_WAV_BYTES:
                        raise WorkerError("Výstup je příliš velký.")
                    output.write(chunk)
                    digest.update(chunk)
                    checkpoint()
                output.flush()
                os.fsync(output.fileno())
        after = os.fstat(source_fd)
        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                or before.st_size != metadata["bytes"] or copied != size or copied == 0):
            raise WorkerError("Výstup se během ověřování změnil.")
        metadata["bytes"] = copied
        if queue.heartbeat(job_id, token):
            raise JobConflict("Storno bylo požadováno.")
        # Hard link publishes the complete file atomically and fails if it exists.
        os.link(partial, final, follow_symlinks=False)
        info = final.lstat(); identity = (info.st_dev, info.st_ino)
        directory_fd = os.open(artifacts, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        try:
            result_format = {'audio_format': audio_format} if audio_format != 'wav' else {}
            queue.finish_artifact(job_id, token, digest.hexdigest(), metadata, **result_format)
        except Exception:
            # Never remove a result when the commit outcome cannot be read.
            try:
                current = queue.get(job_id)
            except Exception:
                raise
            if current.status != "succeeded" or current.result_id != job_id:
                _remove_own_final(final, identity)
            raise
        return final, identity
    finally:
        os.close(source_fd)
        if partial_created:
            partial.unlink(missing_ok=True)


def run_one(queue: JobQueue, runtime: YueRuntime | acestep_worker.AceRuntime, data_dir: Path, *, timeout_seconds: int | None = None, worker_lock_fd: int | None = None, target_job: str | None = None, expected_sequence: int | None = None, not_after: float | None = None, expected_preference_revision: int | None = None) -> RunOutcome:
    if timeout_seconds is not None and (type(timeout_seconds) is not int or not 10 <= timeout_seconds <= 1800):
        raise ValueError("Neplatný časový limit procesu.")
    if not_after is not None and time.time()>=not_after:
        return RunOutcome('idle', None)
    # Pin open files from the digest check through the subprocess launch.
    if isinstance(runtime, acestep_worker.AceRuntime):
        with acestep_worker.verified_files(runtime) as files:
            return _run_verified(queue, runtime, data_dir, files, timeout_seconds, worker_lock_fd, ace=True, target_job=target_job, expected_sequence=expected_sequence, not_after=not_after, expected_preference_revision=expected_preference_revision)
    with verified_files(runtime) as files:
        return _run_verified(queue, runtime, data_dir, files, timeout_seconds, worker_lock_fd, target_job=target_job, expected_sequence=expected_sequence, not_after=not_after, expected_preference_revision=expected_preference_revision)


def _run_verified(queue: JobQueue, runtime: YueRuntime | acestep_worker.AceRuntime, data_dir: Path, files, timeout_seconds: int | None, worker_lock_fd: int | None, *, ace: bool = False, target_job: str | None = None, expected_sequence: int | None = None, not_after: float | None = None, expected_preference_revision: int | None = None) -> RunOutcome:
    root = data_dir.resolve(strict=True)
    if not root.is_dir():
        raise WorkerError("Datová složka není dostupná.")
    staging_root = _private_dir(root, "music-staging")
    artifacts = _private_dir(root, "music-artifacts")
    target = {'job_id':target_job,'expected_sequence':expected_sequence,'not_after':not_after,'expected_preference_revision':expected_preference_revision} if target_job is not None or expected_sequence is not None or not_after is not None or expected_preference_revision is not None else {}
    lease = queue.claim(engine="acestep" if ace else "yue2", model=runtime.model_id, **target)
    if lease is None:
        return RunOutcome("idle", None)
    job = lease.job
    if timeout_seconds is None:
        timeout_seconds = 1200 if not ace and job.duration_seconds > 120 else 600
    staging = Path(tempfile.mkdtemp(prefix=f"{job.id}-", dir=staging_root))
    running = None
    started = time.monotonic(); low_count = 0; highest_nar_step = 0; highest_ace_phase = 0
    try:
        lyric = queue.lyric_for_worker(job.id, lease.token)
        if queue.heartbeat(job.id, lease.token):
            return RunOutcome(queue.acknowledge_cancel(job.id, lease.token).status, job.id, True)
        # This one pinned 8 GB target was measured with roughly 3+ GiB of
        # incremental use. Keep headroom rather than evicting other workloads.
        if _gpu_free_mib() < 4500:
            return RunOutcome(queue.fail(job.id, lease.token, "low_memory").status, job.id, True)
        request = YueRequest(lyric, job.style, job.duration_seconds, job.seed, job.steps, prevent_early_end=job.prevent_early_end)
        starter = acestep_worker.start_verified if ace else start_verified
        verify = acestep_worker.verify_unchanged if ace else verify_unchanged
        running = (starter(files, request, staging, worker_lock_fd=worker_lock_fd) if worker_lock_fd is not None
                   else starter(files, request, staging))
        next_beat = time.monotonic()
        while running.process.poll() is None:
            if time.monotonic() >= next_beat:
                verify(files)
                if ace:
                    phase = running.ace_phase()
                    if phase is not None: highest_ace_phase = max(highest_ace_phase, phase)
                    progress = highest_ace_phase / 100 if highest_ace_phase else None
                else:
                    step = running.nar_step(job.steps)
                    if step is not None: highest_nar_step = max(highest_nar_step, step)
                    progress = highest_nar_step / job.steps if highest_nar_step else None
                if queue.heartbeat(job.id, lease.token, progress=progress):
                    running.stop()
                    return RunOutcome(queue.acknowledge_cancel(job.id, lease.token).status, job.id, True)
                low_count = low_count + 1 if _gpu_free_mib() < 350 else 0
                if low_count >= 3:
                    running.stop()
                    return RunOutcome(queue.fail(job.id, lease.token, "low_memory").status, job.id, True)
                next_beat = time.monotonic() + 3
            if time.monotonic() - started > timeout_seconds:
                running.stop()
                return RunOutcome(queue.fail(job.id, lease.token, "worker_error").status, job.id, True)
            time.sleep(0.5)
        if running.wait(5) != 0:
            return RunOutcome(queue.fail(job.id, lease.token, "worker_error").status, job.id, True)
        verify(files)
        if queue.heartbeat(job.id, lease.token):
            return RunOutcome(queue.acknowledge_cancel(job.id, lease.token).status, job.id, True)
        _publish(queue, job.id, lease.token, staging / "song.wav", artifacts, audio_format=job.audio_format)
        shutil.rmtree(staging)
        return RunOutcome("succeeded", job.id)
    except SandboxExitUnconfirmed:
        # Once bwrap started but its namespace process could not be pinned,
        # leave the lease to expire; neither cancellation nor a terminal
        # failure is confirmed while its descendants may still be alive.
        return RunOutcome('unknown', job.id, True)
    except LeaseLost:
        if running:
            running.stop()
        return RunOutcome("lease_lost", job.id, True)
    except JobConflict:
        if running:
            running.stop()
        try:
            current = queue.get(job.id)
            if current.status == "cancel_requested":
                current = queue.acknowledge_cancel(job.id, lease.token)
            elif current.status == "running":
                current = queue.fail(job.id, lease.token, "source_changed")
            return RunOutcome(current.status, job.id, True)
        except LeaseLost:
            return RunOutcome("lease_lost", job.id, True)
        except Exception:
            return RunOutcome("unknown", job.id, True)
    except Exception:
        if running:
            running.stop()
        try:
            current = queue.get(job.id)
            if current.status == "cancel_requested":
                current = queue.acknowledge_cancel(job.id, lease.token)
            elif current.status == "running":
                current = queue.fail(job.id, lease.token, "worker_error")
            return RunOutcome(current.status, job.id, True)
        except LeaseLost:
            return RunOutcome("lease_lost", job.id, True)
        except Exception:
            return RunOutcome("unknown", job.id, True)
