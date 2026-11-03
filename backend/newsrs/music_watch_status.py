"""Local, bounded observations of the optional music queue watcher."""
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import time

try:
    import fcntl
except ImportError:
    fcntl = None

MAX_AGE_SECONDS = 15
TOKEN = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
PHASES = {'waiting', 'working', 'error'}


def _private_regular(fd: int) -> bool:
    info = os.fstat(fd)
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077 and info.st_nlink == 1


def _unlocked(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    fcntl.flock(fd, fcntl.LOCK_UN)
    return True


def observe(root: Path) -> dict:
    """Return recent evidence, never a guarantee of future availability."""
    unknown = {'state': 'unknown', 'phase': None, 'age_seconds': None}
    offline = {'state': 'offline', 'phase': None, 'age_seconds': None}
    if not sys.platform.startswith('linux') or fcntl is None:
        return unknown
    try:
        info = root.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return unknown
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            lock_fd = os.open(root / '.music-watch.lock', flags)
        except FileNotFoundError:
            return offline
        try:
            if not _private_regular(lock_fd): return unknown
            if _unlocked(lock_fd): return offline
            token = os.read(lock_fd, 33).decode('ascii')
            if TOKEN.fullmatch(token) is None: return unknown
            status_fd = os.open(root / '.music-watch.status', flags)
            try:
                if not _private_regular(status_fd): return unknown
                raw = os.read(status_fd, 513)
            finally:
                os.close(status_fd)
            if len(raw) > 512: return unknown
            value = json.loads(raw)
            if (not isinstance(value, dict) or set(value) != {'instance', 'monotonic', 'phase'}
                    or value['instance'] != token or value['phase'] not in PHASES
                    or type(value['monotonic']) not in (int, float) or not math.isfinite(value['monotonic'])):
                return unknown
            age = time.monotonic() - value['monotonic']
            if not math.isfinite(age) or age < 0: return unknown
            if _unlocked(lock_fd): return offline
            if age > MAX_AGE_SECONDS:
                return {'state': 'stale', 'phase': None, 'age_seconds': None}
            return {'state': 'recent', 'phase': value['phase'], 'age_seconds': int(age)}
        finally:
            os.close(lock_fd)
    except (OSError, ValueError, UnicodeError, TypeError, RecursionError):
        return unknown
