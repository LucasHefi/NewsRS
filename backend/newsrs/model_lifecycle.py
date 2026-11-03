"""Coordinate submitting work with removal of a managed model on Linux."""
from contextlib import contextmanager
from hashlib import sha256
import os
import stat
import sys

from newsrs.local_ui_error import LocalUIError


def file_identity(name: str, info: os.stat_result) -> str:
    """Detect a replaced or modified file between inspection and confirmation."""
    values = (name, info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink,
              info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return sha256('\0'.join(map(str, values)).encode('utf-8')).hexdigest()


def removable_identity(name, info):
    if not sys.platform.startswith('linux'):
        return None
    if (info is None or not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        return None
    return file_identity(name, info)


@contextmanager
def model_operation_lock(root, *, exclusive):
    """Readers enqueue work, while exclusive removal checks and deletes a file."""
    if not sys.platform.startswith('linux'):
        if exclusive:
            raise LocalUIError('Správa stažených modelů je zatím dostupná pouze na Linuxu.')
        yield
        return
    import fcntl
    try:
        fd = os.open(root / '.model-operation.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError:
        raise LocalUIError('Zámek správy modelů nelze bezpečně otevřít.') from None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise LocalUIError('Zámek správy modelů není bezpečný.')
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LocalUIError('Právě probíhá jiná operace s modelem. Zkuste to znovu.') from None
        yield
    finally:
        os.close(fd)
