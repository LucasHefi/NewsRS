"""Experimental Linux-only YuE2 subprocess runner for the music supervisor.

Runs only operator-provided, checksum-pinned files in a fresh bubblewrap
namespace. The output is private staging data, not a published library item.
"""
from dataclasses import dataclass
from newsrs.music_duration import FULL_TEXT_DURATION, MAX_FIXED_DURATION
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import sys
import time
import wave


LIBRARIES = ("libggml.so.0", "libggml-base.so.0", "libggml-cpu.so.0", "libggml-vulkan.so.0")
MAX_WAV_BYTES = 512 * 1024 * 1024


class WorkerError(Exception):
    pass


class SandboxExitUnconfirmed(WorkerError):
    """A spawned sandbox could not be identified and its exit is not proven."""


@dataclass(frozen=True)
class YueRuntime:
    engine_dir: Path
    model: Path
    vae: Path
    # Hashes describe the exact local files; they do not prove origin or licence.
    hashes: dict[str, str]
    model_id: str = "yue2-3b-q8_0"


@dataclass(frozen=True)
class YueRequest:
    lyrics: str
    style: str
    duration_seconds: int
    seed: int = 42
    steps: int = 8
    max_sequence: int = 4096
    prevent_early_end: bool = False

    def __post_init__(self):
        if (not isinstance(self.lyrics, str) or not self.lyrics.strip() or len(self.lyrics) > 20000
                or not isinstance(self.style, str) or len(self.style) > 500
                or any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in self.lyrics + self.style)
                or type(self.duration_seconds) is not int or not 5 <= self.duration_seconds <= FULL_TEXT_DURATION
                or type(self.seed) is not int or not 0 <= self.seed <= 2**31 - 1
                or type(self.steps) is not int or not 1 <= self.steps <= 64
                or type(self.max_sequence) is not int or not 1024 <= self.max_sequence <= 8192):
            raise ValueError("Neplatné parametry hudební úlohy.")
        if type(self.prevent_early_end) is not bool or (self.duration_seconds == FULL_TEXT_DURATION and self.prevent_early_end):
            raise ValueError("Neplatná volba délky hudební úlohy.")

    @property
    def engine_duration(self) -> int:
        return 0 if self.duration_seconds == FULL_TEXT_DURATION else self.duration_seconds

    @property
    def engine_sequence(self) -> int:
        if self.duration_seconds > 180:
            return 8192
        if self.duration_seconds > 120:
            return max(self.max_sequence, 6144)
        return self.max_sequence

    def engine_payload(self) -> dict:
        data = {"style": self.style, "lyrics": self.lyrics, "cot": "off", "duration": self.engine_duration,
                "lm_seed": self.seed, "seed": self.seed, "steps": self.steps, "output_format": "wav16"}
        # The pinned YuE2 runtime uses one semantic frame per 40 ms.
        if self.duration_seconds == FULL_TEXT_DURATION:
            data["semantic_sampling"] = {"max_tokens": MAX_FIXED_DURATION * 25}
        elif self.prevent_early_end:
            data["semantic_sampling"] = {"min_tokens": self.duration_seconds * 25}
        return data


def _hash_fd(fd: int) -> str:
    digest = hashlib.sha256()
    while chunk := os.read(fd, 1024 * 1024):
        digest.update(chunk)
    os.lseek(fd, 0, os.SEEK_SET)
    return digest.hexdigest()


@dataclass(frozen=True)
class VerifiedFiles:
    paths: dict[str, Path]
    descriptors: dict[str, int]
    signatures: dict[str, tuple[int, int, int, int, int]]


def _signature(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def verify_unchanged(files: VerifiedFiles) -> None:
    if any(_signature(os.fstat(fd)) != files.signatures[name] for name, fd in files.descriptors.items()):
        raise WorkerError("Soubor enginu nebo modelu se během práce změnil.")


@contextmanager
def verified_files(runtime: YueRuntime):
    if sys.platform != "linux":
        raise WorkerError("Izolovaný YuE2 worker je zatím dostupný pouze pro Linux.")
    root = runtime.engine_dir.resolve(strict=True)
    if not root.is_dir():
        raise WorkerError("Složka enginu není dostupná.")
    keys = ("yue-synth", *LIBRARIES, "model", "vae")
    if set(runtime.hashes) != set(keys) or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in runtime.hashes.values()):
        raise WorkerError("Chybí přesné kontrolní součty souborů enginu a modelu.")
    files = {name: (root / name).resolve(strict=True) for name in ("yue-synth", *LIBRARIES)}
    if any(not path.is_relative_to(root) for path in files.values()):
        raise WorkerError("Soubor enginu je mimo jeho schválenou složku.")
    files.update(model=runtime.model.resolve(strict=True), vae=runtime.vae.resolve(strict=True))
    descriptors = {}
    signatures = {}
    try:
        for name, path in files.items():
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            descriptors[name] = fd
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or _hash_fd(fd) != runtime.hashes[name]:
                raise WorkerError("Kontrolní součet souboru enginu nebo modelu nesouhlasí.")
            after = os.fstat(fd)
            if _signature(before) != _signature(after):
                raise WorkerError("Soubor se během kontroly změnil.")
            signatures[name] = _signature(after)
        if not os.fstat(descriptors["yue-synth"]).st_mode & 0o111:
            raise WorkerError("Soubor enginu není spustitelný.")
        yield VerifiedFiles(files, descriptors, signatures)
    finally:
        for fd in descriptors.values():
            os.close(fd)


def _write_request(work: Path, request: YueRequest) -> None:
    path = work / "request.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(request.engine_payload(), out, ensure_ascii=False)


def build_command(files: VerifiedFiles, work: Path, request: YueRequest) -> list[str]:
    command = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/usr", "/usr",
               "--ro-bind", "/lib", "/lib", "--ro-bind", "/lib64", "/lib64",
               "--ro-bind", "/etc/ld.so.cache", "/etc/ld.so.cache", "--proc", "/proc", "--dev", "/dev",
               "--dev-bind", "/dev/dri", "/dev/dri", "--dev-bind", "/dev/nvidia0", "/dev/nvidia0",
               "--dev-bind", "/dev/nvidiactl", "/dev/nvidiactl", "--dev-bind", "/dev/nvidia-uvm", "/dev/nvidia-uvm",
               "--dir", "/engine", "--dir", "/models", "--tmpfs", "/tmp"]
    for name in ("yue-synth", *LIBRARIES):
        command += ["--ro-bind-fd", str(files.descriptors[name]), f"/engine/{name}"]
    command += ["--ro-bind-fd", str(files.descriptors["model"]), "/models/model.gguf", "--ro-bind-fd", str(files.descriptors["vae"]), "/models/vae.gguf",
                "--bind", str(work), "/work", "--chdir", "/work", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
                "--setenv", "LD_LIBRARY_PATH", "/engine", "--setenv", "XDG_CACHE_HOME", "/tmp/cache",
                "/engine/yue-synth", "--model", "/models/model.gguf", "--vae", "/models/vae.gguf",
                "--request", "/work/request.json", "--out", "/work/song.wav", "--max-seq", str(request.engine_sequence),
                "--device", "Vulkan0", "--duration", str(request.engine_duration), "--lm-seed", str(request.seed),
                "--seed", str(request.seed), "--steps", str(request.steps)]
    return command


def _sandbox_reaper(process: subprocess.Popen, info_fd: int) -> int:
    """Pin bwrap's PID-namespace init before it can be reused by another process."""
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        raise WorkerError('Bezpečné sledování hudebního procesu není dostupné.')
    deadline = time.monotonic() + 10
    content = b''
    value = None
    while time.monotonic() < deadline and len(content) <= 8192:
        ready, _, _ = select.select([info_fd], [], [], min(.2, max(0, deadline - time.monotonic())))
        if not ready:
            continue
        chunk = os.read(info_fd, 8193 - len(content))
        if not chunk:
            break
        content += chunk
        try:
            value = json.loads(content)
            break
        except (ValueError, UnicodeError):
            continue
    if (not isinstance(value, dict) or type(value.get('child-pid')) is not int
            or value['child-pid'] < 2 or value['child-pid'] == process.pid):
        raise WorkerError('Izolovaný hudební proces se nepodařilo ověřit.')
    pid = value['child-pid']
    try:
        fd = os.pidfd_open(pid)
    except OSError:
        raise WorkerError('Izolovaný hudební proces se nepodařilo ověřit.') from None
    try:
        # bwrap reports the direct child in our PID namespace. Pin the PID
        # before checking its parent so a reused PID can never be signalled.
        raw = (Path('/proc') / str(pid) / 'stat').read_text()
        fields = raw[raw.rfind(')') + 2:].split()
        if (len(fields) < 2 or int(fields[1]) != process.pid or process.poll() is not None
                or select.select([fd], [], [], 0)[0]):
            raise WorkerError('Izolovaný hudební proces se nepodařilo ověřit.')
        return fd
    except (OSError, ValueError, IndexError, WorkerError):
        os.close(fd)
        raise WorkerError('Izolovaný hudební proces se nepodařilo ověřit.') from None


class RunningYue:
    def __init__(self, process: subprocess.Popen, log, reaper_fd: int | None = None):
        self.process = process
        self._log = log
        self._reaper_fd = reaper_fd

    def _wait_reaper(self, timeout: float) -> bool:
        return self._reaper_fd is None or bool(select.select([self._reaper_fd], [], [], timeout)[0])

    def _close_reaper(self) -> None:
        if self._reaper_fd is not None:
            os.close(self._reaper_fd)
            self._reaper_fd = None

    def nar_step(self, expected_steps: int) -> int | None:
        """Read bounded complete NAR step lines without moving the writer's offset."""
        if type(expected_steps) is not int or not 1 <= expected_steps <= 64 or self._log.closed:
            return None
        try:
            fd = self._log.fileno()
            size = os.fstat(fd).st_size
            start = max(0, size - 16384)
            chunk = os.pread(fd, size - start, start)
        except (OSError, ValueError):
            return None
        lines = chunk.split(b'\n')
        if start: lines = lines[1:]  # First line may be truncated.
        lines = lines[:-1]  # Ignore a line the engine is still writing.
        found = []
        for line in lines:
            match = re.match(rb'^\[NAR\] Step ([1-9][0-9]?)/([1-9][0-9]?),', line)
            if match:
                step, total = map(int, match.groups())
                if total == expected_steps and step <= total:
                    found.append(step)
        return max(found, default=None)

    def ace_phase(self) -> int | None:
        """Read only complete, fixed ACE-Step phase markers from the owned log."""
        if self._log.closed:
            return None
        try:
            fd = self._log.fileno()
            size = os.fstat(fd).st_size
            start = max(0, size - 16384)
            chunk = os.pread(fd, size - start, start)
        except (OSError, ValueError):
            return None
        lines = chunk.split(b'\n')
        if start: lines = lines[1:]
        found = [int(match.group(1)) for line in lines[:-1]
                 if (match := re.fullmatch(rb'\[NEWSRS ACE\] (51|52|80|99)', line))]
        return max(found, default=None)

    def wait(self, timeout_seconds: float = 600) -> int:
        if not isinstance(timeout_seconds, (int, float)) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("Neplatný časový limit.")
        try:
            result = self.process.wait(timeout=timeout_seconds)
            if not self._wait_reaper(5):
                self.stop()
                raise WorkerError('Ukončení izolovaného hudebního procesu nelze potvrdit.')
            self._close_reaper()
            return result
        except subprocess.TimeoutExpired:
            self.stop()
            raise WorkerError("Hudební proces překročil časový limit.") from None
        finally:
            if self.process.poll() is not None:
                self._log.close()

    def stop(self) -> None:
        try:
            if self.process.poll() is None:
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(self.process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    self.process.wait(timeout=5)
            if not self._wait_reaper(5):
                try:
                    signal.pidfd_send_signal(self._reaper_fd, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if not self._wait_reaper(5):
                    raise WorkerError('Ukončení izolovaného hudebního procesu nelze potvrdit.')
            self._close_reaper()
        finally:
            self._log.close()


def start(runtime: YueRuntime, request: YueRequest, work_dir: Path) -> RunningYue:
    with verified_files(runtime) as files:
        return start_verified(files, request, work_dir)


def start_verified(files: VerifiedFiles, request: YueRequest, work_dir: Path, *, worker_lock_fd: int | None = None) -> RunningYue:
    """Start files just validated by this process; internal supervisor use only."""
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        raise WorkerError('Bezpečné sledování hudebního procesu není dostupné.')
    work = work_dir.resolve(strict=True)
    if not work.is_dir() or any(work.iterdir()):
        raise WorkerError("Pracovní složka musí být prázdná.")
    if any(path.is_relative_to(work) for path in files.paths.values()):
        raise WorkerError("Složka výstupu nesmí obsahovat engine ani model.")
    verify_unchanged(files)
    work.chmod(0o700)
    _write_request(work, request)
    log_fd = os.open(work / "worker.log", os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    log = os.fdopen(log_fd, "w+b")
    info_read = info_write = None
    process = None
    try:
        info_read, info_write = os.pipe2(os.O_CLOEXEC)
        command = build_command(files, work, request)
        command[1:1] = ['--info-fd', str(info_write)]
        passed_fds = tuple(files.descriptors.values()) + (info_write,)
        if worker_lock_fd is not None:
            # Caller owns an exclusive flock; bwrap keeps this same open file
            # description until its sandbox ends, including after our death.
            if type(worker_lock_fd) is not int or worker_lock_fd < 3 or not stat.S_ISREG(os.fstat(worker_lock_fd).st_mode):
                raise WorkerError("Zámek pracovního procesu není platný.")
            command[1:1] = ["--sync-fd", str(worker_lock_fd)]
            passed_fds += (worker_lock_fd,)
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                   pass_fds=passed_fds)
        os.close(info_write); info_write = None
        reaper_fd = _sandbox_reaper(process, info_read)
    except Exception as error:
        if process is not None:
            try:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
        log.close()
        if process is not None:
            raise SandboxExitUnconfirmed('Ukončení izolovaného hudebního procesu nelze potvrdit.') from error
        raise
    finally:
        if info_read is not None:
            os.close(info_read)
        if info_write is not None:
            os.close(info_write)
    return RunningYue(process, log, reaper_fd)


def inspect_wav_fd(fd: int) -> dict[str, int]:
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 44 <= info.st_size <= MAX_WAV_BYTES:
            raise WorkerError("Výstup není platný WAV v povolené velikosti.")
        with os.fdopen(os.dup(fd), "rb") as stream, wave.open(stream, "rb") as audio:
            channels, rate, width, frames = audio.getnchannels(), audio.getframerate(), audio.getsampwidth(), audio.getnframes()
            if channels != 2 or rate != 48000 or width != 2 or frames <= 0 or audio.getcomptype() != "NONE":
                raise WorkerError("Výstup WAV má nepodporovaný formát.")
            expected_bytes = frames * channels * width
            if expected_bytes > info.st_size:
                raise WorkerError("Výstup WAV je neúplný.")
            total = 0
            while chunk := audio.readframes(65536):
                total += len(chunk)
            if total != expected_bytes:
                raise WorkerError("Výstup WAV je neúplný.")
        return {"channels": channels, "sample_rate": rate, "sample_width": width, "frames": frames, "bytes": info.st_size}
    except (wave.Error, EOFError):
        raise WorkerError("Výstup není platný WAV.") from None


def inspect_wav(path: Path) -> dict[str, int]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        return inspect_wav_fd(fd)
    finally:
        os.close(fd)
