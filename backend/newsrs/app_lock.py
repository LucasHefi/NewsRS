"""Exclusive lock for local NewsRS UI instances sharing one data directory."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat

from newsrs.local_ui_error import LocalUIError


@contextmanager
def desktop_lock(path: Path):
    lock_path = path.parent / '.newsrs-desktop.lock'
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise LocalUIError('Zámek aplikace není bezpečný.')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LocalUIError('NewsRS už s touto databází běží.') from exc
        yield
    finally:
        os.close(fd)
