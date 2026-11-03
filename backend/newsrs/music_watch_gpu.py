"""Fresh, bounded GPU readings from the separately started music watcher.

The watcher only publishes its own observation into the private data folder.
Readers require the watcher's current lock identity and reject stale data.
"""
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time

from newsrs.music_watch_status import TOKEN, _private_regular, _unlocked

FILE = '.music-watch.gpu'
MAX_BYTES = 16384
MAX_AGE = 12.0
INTERVAL = 4.0


def sample(root: Path, token: str) -> None:
    from newsrs.system_metrics import parse_gpus, read_gpu_csv
    raw = read_gpu_csv()
    if raw is not None and (len(raw.encode('utf-8')) > MAX_BYTES - 1024 or parse_gpus(raw) is None):
        raw = None
    observed_at = datetime.now(timezone.utc).isoformat()
    value = {'instance': token, 'monotonic': time.monotonic(), 'observed_at': observed_at, 'csv': raw}
    encoded = json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    if len(encoded) > MAX_BYTES:
        return
    temporary = None
    try:
        fd, name = tempfile.mkstemp(prefix='.music-watch-gpu-', dir=root)
        temporary = Path(name)
        with os.fdopen(fd, 'wb') as output:
            if output.write(encoded) != len(encoded):
                raise OSError('Incomplete GPU observation')
        os.replace(temporary, root / FILE)
    except OSError:
        pass
    finally:
        if temporary is not None:
            try: temporary.unlink(missing_ok=True)
            except OSError: pass


def run(root: Path, token: str, stop) -> None:
    while not stop.is_set():
        try:
            sample(root, token)
        except Exception:
            # Sensor failure must not affect or stop music generation.
            pass
        if stop.wait(INTERVAL):
            break


def observe_gpu(root: Path) -> dict | None:
    """Return a recent validated sample only while the producing watcher owns its lock."""
    from newsrs.system_metrics import parse_gpus
    root_fd = lock_fd = gpu_fd = None
    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        root_info = os.fstat(root_fd)
        if not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != os.getuid() or root_info.st_mode & 0o077:
            return None
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        lock_fd = os.open('.music-watch.lock', flags, dir_fd=root_fd)
        if not _private_regular(lock_fd) or _unlocked(lock_fd):
            return None
        token = os.read(lock_fd, 33).decode('ascii')
        if TOKEN.fullmatch(token) is None:
            return None
        gpu_fd = os.open(FILE, flags, dir_fd=root_fd)
        if not _private_regular(gpu_fd):
            return None
        raw = os.read(gpu_fd, MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        value = json.loads(raw)
        if (not isinstance(value, dict) or set(value) != {'instance', 'monotonic', 'observed_at', 'csv'}
                or value['instance'] != token or type(value['monotonic']) not in (int, float)
                or not math.isfinite(value['monotonic']) or not isinstance(value['observed_at'], str)
                or not isinstance(value['csv'], str)):
            return None
        elapsed = time.monotonic() - value['monotonic']
        timestamp = datetime.fromisoformat(value['observed_at'])
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            return None
        wall_age = (datetime.now(timezone.utc) - timestamp).total_seconds()
        if not 0 <= elapsed <= MAX_AGE or not -2 <= wall_age <= MAX_AGE:
            return None
        devices = parse_gpus(value['csv'])
        if devices is None or _unlocked(lock_fd):
            return None
        os.lseek(lock_fd, 0, os.SEEK_SET)
        if os.read(lock_fd, 33).decode('ascii') != token:
            return None
        return {'devices': devices, 'observed_at': timestamp.astimezone(timezone.utc).isoformat()}
    except (OSError, ValueError, UnicodeError, TypeError, OverflowError, RecursionError):
        return None
    finally:
        for fd in (gpu_fd, lock_fd, root_fd):
            if fd is not None:
                os.close(fd)
