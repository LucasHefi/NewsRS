"""One cross-process lease for VST3 discovery and live checks on Linux."""
import os
import stat
import sys
import threading

from newsrs.db import default_database_path


class ScanLock:
    """Retain the existing nonblocking Lock interface while also using flock.

    The open, verified lock file stays locked until the scan finishes or its
    process exits. Directory and file replacement are rejected rather than
    silently falling back to a process-local lock.
    """
    def __init__(self, name='.vst3-scan.lock'):
        if name not in ('.vst3-scan.lock', '.vst3-preview.lock'):
            raise ValueError('Invalid VST3 lock name')
        self._name = name
        self._thread = threading.Lock()
        self._fd = None

    def acquire(self, blocking=True, timeout=-1):
        if timeout != -1:
            acquired = self._thread.acquire(blocking, timeout)
        else:
            acquired = self._thread.acquire(blocking)
        if not acquired:
            return False
        directory = None; fd = None
        try:
            if sys.platform != 'linux':
                return False
            import fcntl
            directory = os.open(default_database_path().parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            info = os.fstat(directory)
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                return False
            fd = os.open(self._name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
            info = os.fstat(fd)
            named = os.stat(self._name, dir_fd=directory, follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1
                    or (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino)):
                return False
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            self._fd = fd; fd = None
            return True
        except (OSError, ValueError):
            return False
        finally:
            if directory is not None: os.close(directory)
            if fd is not None: os.close(fd)
            if self._fd is None: self._thread.release()

    def release(self):
        if self._fd is None:
            raise RuntimeError('release unlocked lock')
        fd = self._fd; self._fd = None
        try: os.close(fd)
        finally: self._thread.release()
