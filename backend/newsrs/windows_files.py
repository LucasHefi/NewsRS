"""Windows file primitives used by the still-disabled Windows restore flow.

The caller must establish that ancestor directories are safe. These helpers do
not establish ACL privacy or protect against replacement of an ancestor path.
"""
from contextlib import ExitStack, contextmanager
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys


@contextmanager
def hold_directory(path: Path):
    """Hold a non-reparse directory open without granting delete sharing.

    This protects the final directory while held, not its ancestors or ACL.
    """
    if sys.platform != 'win32':
        raise OSError('Windows directory primitive used on another platform')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # FILE_LIST_DIRECTORY and FILE_READ_ATTRIBUTES, sharing read/write but not
    # delete, OPEN_EXISTING, BACKUP_SEMANTICS and OPEN_REPARSE_POINT. Attribute
    # access alone does not necessarily enforce delete sharing restrictions.
    handle = kernel.CreateFileW(str(path), 0x1 | 0x80, 0x1 | 0x2, None, 3, 0x02000000 | 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        class FileAttributeTagInfo(ctypes.Structure):
            _fields_ = [('attributes', wintypes.DWORD), ('tag', wintypes.DWORD)]
        info = FileAttributeTagInfo()
        # FileAttributeTagInfo = 9. Reject all reparse points, not only symlinks.
        if not kernel.GetFileInformationByHandleEx(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not info.attributes & 0x10 or info.attributes & 0x400:
            raise OSError('Destination parent is not an ordinary directory')
        yield
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def hold_directory_tree(root: Path, target: Path):
    """Hold root and every directory to target; callers must secure root's parent."""
    root, target = Path(root).absolute(), Path(target).absolute()
    if '..' in root.parts or '..' in target.parts:
        raise OSError('Directory traversal is not permitted')
    try:
        relative = target.relative_to(root)
    except ValueError:
        raise OSError('Destination is outside the guarded directory') from None
    with ExitStack() as stack:
        current = root
        stack.enter_context(hold_directory(current))
        for component in relative.parts:
            current = current / component
            stack.enter_context(hold_directory(current))
        yield


def create_new_regular_file(path: Path) -> int:
    """Return a binary writable fd for a newly created, non-reparse disk file."""
    if sys.platform != 'win32':
        raise OSError('Windows file primitive used on another platform')
    import msvcrt

    class FileInformation(ctypes.Structure):
        _fields_ = [('attributes', wintypes.DWORD), ('created', wintypes.FILETIME),
                    ('accessed', wintypes.FILETIME), ('written', wintypes.FILETIME),
                    ('volume', wintypes.DWORD), ('size_high', wintypes.DWORD),
                    ('size_low', wintypes.DWORD), ('links', wintypes.DWORD),
                    ('index_high', wintypes.DWORD), ('index_low', wintypes.DWORD)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    kernel.GetFileType.argtypes = [wintypes.HANDLE]
    kernel.GetFileType.restype = wintypes.DWORD
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInformation)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # CREATE_NEW fails if the final name already exists; do not permit sharing
    # while writing. OPEN_REPARSE_POINT avoids following a final reparse point.
    handle = create(str(path), 0x40000000, 0, None, 1, 0x80 | 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = FileInformation()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if kernel.GetFileType(handle) != 1 or info.attributes & (0x10 | 0x400) or info.links != 1:
            raise OSError('Created file is not an ordinary single-link disk file')
        fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return fd
