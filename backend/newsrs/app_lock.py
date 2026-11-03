"""Exclusive lock for local NewsRS UI instances sharing one data directory."""
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import sys

from newsrs.local_ui_error import LocalUIError


@contextmanager
def desktop_lock(path: Path):
    if sys.platform == 'win32':
        with _windows_desktop_lock(path):
            yield
        return
    if not sys.platform.startswith('linux'):
        raise LocalUIError('Zámek aplikace není na tomto systému dostupný.')
    import fcntl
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


@contextmanager
def _windows_desktop_lock(path: Path):
    """Hold a named kernel object while this process uses the data directory.

    Resolving the existing directory handles normal case and symlink aliases;
    this is coordination, not a security boundary against other local users.
    """
    import ctypes
    from ctypes import wintypes
    import hashlib

    directory = str(path.parent.resolve(strict=True)).casefold()
    name = 'Global\\NewsRS-desktop-' + hashlib.sha256(directory.encode('utf-8', 'surrogatepass')).hexdigest()
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, False, name)
    error = ctypes.get_last_error()
    if not handle:
        raise LocalUIError('Zámek aplikace nelze vytvořit.')
    try:
        if error == 183:  # ERROR_ALREADY_EXISTS
            raise LocalUIError('NewsRS už s touto databází běží.')
        yield
    finally:
        kernel.CloseHandle(handle)
