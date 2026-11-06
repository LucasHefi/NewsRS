"""Internal Windows YuE2 queue coordinator, not exposed by the application.

This does not isolate native code or discover trusted engine/model files.
Use only in explicitly provisioned experiments with trusted inputs.
"""
from dataclasses import dataclass
from pathlib import Path
import sys
from threading import Event, Lock, Thread
from uuid import uuid4

from newsrs.job_queue import LeaseLost
from newsrs.windows_yue_output import OutputError
from newsrs.windows_yue_process import ProcessExitUnconfirmed, run_attempt
from newsrs.windows_yue_publication import publish_staged
from newsrs.yue_worker import YueRequest


@dataclass(frozen=True)
class Outcome:
    status: str
    job_id: str | None
    staging: str | None = None
    request_removed: bool = False


class _Cancelled(Exception): pass
class _HeartbeatFailed(Exception): pass


def _ensure_private(parent: Path, name: str) -> Path:
    from newsrs.windows_files import create_private_directory, hold_directory, require_private_directory_acl
    target = parent / name
    with hold_directory(parent):
        try: create_private_directory(target)
        except FileExistsError: pass
        with hold_directory(target): require_private_directory_acl(target)
    return target


def _remove_completed_request(root: Path, staging: Path) -> bool:
    """Remove only a verified request file after confirmed publication."""
    from newsrs.windows_files import (delete_open_file_on_close, hold_directory_tree,
                                      open_existing_regular_file, require_private_directory_acl)
    import os
    try:
        with hold_directory_tree(root, staging):
            require_private_directory_acl(staging)
            fd = open_existing_regular_file(staging / 'request.json', for_delete=True)
            try: delete_open_file_on_close(fd)
            finally: os.close(fd)
        return True
    except OSError:
        return False


def run_one(queue, expected, data_dir: Path, *, model: str, device='CPU', timeout_seconds=600):
    """Claim one matching job and retain its private staging directory.

    The caller must provide separately trusted input identities. A Windows
    file lock excludes another cooperating instance while held by this process
    or the cooperative launcher and engine; further descendants are unproven.
    This internal experiment never runs from public API.
    """
    if sys.platform != 'win32': raise OSError('Windows worker není dostupný.')
    from newsrs.windows_files import hold_directory_tree, require_private_directory_acl
    root = Path(data_dir)
    if not root.is_absolute() or '..' in root.parts: raise ValueError('Neplatná datová složka.')
    with hold_directory_tree(Path(root.anchor), root):
        require_private_directory_acl(root)
        from newsrs.windows_bridge_lock import hold_music_worker_lock
        with hold_music_worker_lock(root) as lock_handle:
            return _run_locked(queue, expected, root, model=model, device=device, timeout_seconds=timeout_seconds,
                               lock_handle=lock_handle)


def _run_locked(queue, expected, root, *, model, device, timeout_seconds, lock_handle):
    from newsrs.windows_files import create_private_directory, hold_directory_tree
    staging_root = _ensure_private(root, 'music-staging')
    artifacts = _ensure_private(root, 'music-artifacts')
    lease = queue.claim(engine='yue2', model=model)
    if lease is None: return Outcome('idle', None)
    job = lease.job
    staging = staging_root / f'{job.id}-{uuid4().hex}'
    with hold_directory_tree(root, staging_root): create_private_directory(staging)
    stopped = Event(); cancelled = Event(); errors = []; progress_lock = Lock(); highest_step = [0]
    def progress(step):
        with progress_lock: highest_step[0] = max(highest_step[0], step)
    def monitor():
        while not stopped.is_set():
            try:
                with progress_lock: value = highest_step[0] / job.steps if highest_step[0] else None
                if queue.heartbeat(job.id, lease.token, progress=value):
                    cancelled.set(); return
            except Exception as error:
                errors.append(error); return
            stopped.wait(3)
    watcher = Thread(target=monitor, name='newsrs-windows-yue-heartbeat', daemon=True)
    watcher.start()
    def check():
        if errors: raise _HeartbeatFailed() from errors[0]
        if cancelled.is_set(): raise _Cancelled()
    def finish_state(code='worker_error'):
        current = queue.get(job.id)
        if current.status == 'cancel_requested':
            current = queue.acknowledge_cancel(job.id, lease.token)
        elif current.status == 'running':
            current = queue.fail(job.id, lease.token, code)
        return Outcome(current.status, job.id, str(staging))
    try:
        lyric = queue.lyric_for_worker(job.id, lease.token)
        request = YueRequest(lyric, job.style, job.duration_seconds, job.seed, job.steps,
                             prevent_early_end=job.prevent_early_end)
        result = run_attempt(expected, request, staging, device=device, timeout_seconds=timeout_seconds,
                             check=check, lock_handle=lock_handle, progress=progress)
        check()
        if result['timed_out'] or result['exit_code'] != 0:
            return Outcome(queue.fail(job.id, lease.token, 'worker_error').status, job.id, str(staging))
        if queue.heartbeat(job.id, lease.token): raise _Cancelled()
        publish_staged(queue, job.id, lease.token, staging, artifacts)
        return Outcome('succeeded', job.id, str(staging), _remove_completed_request(root, staging))
    except ProcessExitUnconfirmed:
        return Outcome('unknown', job.id, str(staging))
    except _HeartbeatFailed:
        return Outcome('lease_lost' if errors and isinstance(errors[0], LeaseLost) else 'unknown', job.id, str(staging))
    except LeaseLost:
        return Outcome('lease_lost', job.id, str(staging))
    except OutputError:
        try: return finish_state('invalid_output')
        except LeaseLost: return Outcome('lease_lost', job.id, str(staging))
        except Exception: return Outcome('unknown', job.id, str(staging))
    except Exception:
        try: return finish_state()
        except LeaseLost: return Outcome('lease_lost', job.id, str(staging))
        except Exception: return Outcome('unknown', job.id, str(staging))
    finally:
        stopped.set(); watcher.join(timeout=10)
