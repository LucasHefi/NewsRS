"""Exclusive process-lifetime lock for a protected Windows data directory."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys


class BridgeBusyError(OSError):
    pass


@contextmanager
def hold_bridge_lock(root: Path):
    """Hold an ordinary single-link file without sharing until exit.

    The caller must hold and validate the directory and its ancestors.
    The lock file is retained; the OS releases the handle on process death.
    """
    if sys.platform != 'win32': raise OSError('Windows lock requires Windows')
    class FileInformation(ctypes.Structure):
        _fields_ = [('attributes', wintypes.DWORD), ('created', wintypes.FILETIME),
                    ('accessed', wintypes.FILETIME), ('written', wintypes.FILETIME),
                    ('volume', wintypes.DWORD), ('size_high', wintypes.DWORD),
                    ('size_low', wintypes.DWORD), ('links', wintypes.DWORD),
                    ('index_high', wintypes.DWORD), ('index_low', wintypes.DWORD)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileType.argtypes = [wintypes.HANDLE]; kernel.GetFileType.restype = wintypes.DWORD
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInformation)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]; kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(Path(root) / '.hls-bridge.lock'), 0x80000000 | 0x40000000,
                                0, None, 4, 0x80 | 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        code = ctypes.get_last_error()
        if code in (32, 33): raise BridgeBusyError('Audio bridge already running')
        raise ctypes.WinError(code)
    try:
        info = FileInformation()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if kernel.GetFileType(handle) != 1 or info.attributes & (0x10 | 0x400) or info.links != 1:
            raise OSError('Unsafe bridge lock file')
        yield
    finally:
        kernel.CloseHandle(handle)
