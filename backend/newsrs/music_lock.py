"""Coordinate migrations with the Linux music watcher and worker."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat
import sys

from newsrs.local_ui_error import LocalUIError


@contextmanager
def quiet_music(root: Path):
    """Exclude the known watcher and sandboxed music worker while held."""
    if not sys.platform.startswith('linux'):
        raise LocalUIError('Zámek hudebního procesu není na tomto systému dostupný.')
    import fcntl
    with ExitStack() as stack:
        for name in ('.music-watch.lock', '.music-worker.lock'):
            try:
                fd = os.open(root / name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            except OSError:
                raise LocalUIError('Zámek hudebního procesu nelze bezpečně otevřít.') from None
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise LocalUIError('Zámek hudebního procesu není bezpečný.')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LocalUIError('Nejprve ukončete hudební proces NewsRS.') from None
        yield
