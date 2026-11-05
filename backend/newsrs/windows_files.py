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


def _current_user_sid() -> str:
    """Return the current Windows token user SID as a string."""
    if sys.platform != 'win32':
        raise OSError('Windows security primitive used on another platform')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True, winmode=0x00000800)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        length = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(length))
        if not 0 < length.value <= 65536:
            raise OSError('Cannot determine token user')
        data = ctypes.create_string_buffer(length.value)
        if not advapi.GetTokenInformation(token, 1, data, len(data), ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(data, ctypes.POINTER(ctypes.c_void_p))[0]
        text = ctypes.c_void_p()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.wstring_at(text)
        finally:
            kernel.LocalFree(text)
    finally:
        kernel.CloseHandle(token)


def create_private_directory(path: Path) -> None:
    """Create a new directory with a protected user-and-SYSTEM DACL.

    The caller must hold and validate its parent; this does not establish the
    security of higher ancestors or protect against privileged administrators.
    """
    if sys.platform != 'win32':
        raise OSError('Windows security primitive used on another platform')
    if not path.is_absolute():
        raise OSError('An absolute destination is required')
    sid = _current_user_sid()
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True, winmode=0x00000800)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    class SecurityAttributes(ctypes.Structure):
        _fields_ = [('length', wintypes.DWORD), ('descriptor', ctypes.c_void_p), ('inherit', wintypes.BOOL)]
    kernel.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes)]
    kernel.CreateDirectoryW.restype = wintypes.BOOL
    descriptor = ctypes.c_void_p()
    sddl = f'O:{sid}D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)'
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        if not kernel.CreateDirectoryW(str(path), ctypes.byref(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.LocalFree(descriptor)


def require_private_directory_acl(path: Path) -> None:
    """Accept only our exact protected user-and-SYSTEM inheritable DACL.

    This is a conservative metadata check, not an access check for another
    user. Callers must also secure ancestors and guard against ACL changes.
    """
    if sys.platform != 'win32':
        raise OSError('Windows security primitive used on another platform')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    advapi = ctypes.WinDLL('advapi32', use_last_error=True, winmode=0x00000800)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    advapi.GetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    advapi.GetSecurityInfo.restype = wintypes.DWORD
    advapi.GetSecurityDescriptorControl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)]
    advapi.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int]
    advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    class AclInfo(ctypes.Structure):
        _fields_ = [('count', wintypes.DWORD), ('used', wintypes.DWORD), ('free', wintypes.DWORD)]
    class AceHeader(ctypes.Structure):
        _fields_ = [('kind', ctypes.c_ubyte), ('flags', ctypes.c_ubyte), ('size', wintypes.WORD)]
    def sid_string(sid):
        value = ctypes.c_void_p()
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(value)):
            raise ctypes.WinError(ctypes.get_last_error())
        try: return ctypes.wstring_at(value)
        finally: kernel.LocalFree(value)
    with hold_directory(path):
        handle = kernel.CreateFileW(str(path), 0x00020000, 0x1 | 0x2, None, 3,
                                    0x02000000 | 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        descriptor, owner, dacl = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        try:
            error = advapi.GetSecurityInfo(handle, 1, 0x1 | 0x4, ctypes.byref(owner), None,
                                           ctypes.byref(dacl), None, ctypes.byref(descriptor))
            if error: raise ctypes.WinError(error)
            current = _current_user_sid()
            control, revision = wintypes.WORD(), wintypes.DWORD()
            if (not owner.value or not dacl.value or sid_string(owner) != current or
                    not advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)) or
                    not control.value & 0x1000):
                raise OSError('Directory owner or protected DACL is invalid')
            info = AclInfo()
            if not advapi.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), 2):
                raise ctypes.WinError(ctypes.get_last_error())
            if info.count != 2:
                raise OSError('Directory DACL is not private')
            found = set()
            for index in range(info.count):
                entry = ctypes.c_void_p()
                if not advapi.GetAce(dacl, index, ctypes.byref(entry)):
                    raise ctypes.WinError(ctypes.get_last_error())
                header = AceHeader.from_address(entry.value)
                if header.kind != 0 or header.flags != 0x3 or header.size < 16:
                    raise OSError('Unsupported directory access rule')
                mask = wintypes.DWORD.from_address(entry.value + 4).value
                sid = sid_string(ctypes.c_void_p(entry.value + 8))
                if mask != 0x1f01ff or sid not in (current, 'S-1-5-18') or sid in found:
                    raise OSError('Directory access rule is not private')
                found.add(sid)
            if found != {current, 'S-1-5-18'}:
                raise OSError('Directory access rules are incomplete')
        finally:
            if descriptor.value: kernel.LocalFree(descriptor)
            kernel.CloseHandle(handle)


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


def flush_directory(path: Path) -> None:
    """Request a Windows directory flush; fail if the filesystem rejects it."""
    if sys.platform != 'win32':
        raise OSError('Windows directory primitive used on another platform')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    kernel.FlushFileBuffers.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    with hold_directory(path):
        handle = kernel.CreateFileW(str(path), 0x40000000, 0x1 | 0x2, None, 3, 0x02000000 | 0x00200000, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not kernel.FlushFileBuffers(handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.CloseHandle(handle)


def create_new_regular_file(path: Path, *, for_rename: bool = False) -> int:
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
    handle = create(str(path), 0x40000000 | (0x00010000 if for_rename else 0), 0, None, 1, 0x80 | 0x00200000, None)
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


def rename_open_file_no_replace(fd: int, destination: Path) -> None:
    """Atomically rename our delete-capable handle without replacing a target.

    Callers must hold and validate destination ancestors and keep the handle
    open through the operation. This does not check destination ACLs.
    """
    if sys.platform != 'win32':
        raise OSError('Windows file primitive used on another platform')
    import msvcrt
    destination = Path(destination)
    if not destination.is_absolute() or '..' in destination.parts or not destination.name:
        raise OSError('An absolute destination is required')
    class RenameInfo(ctypes.Structure):
        _fields_ = [('replace', ctypes.c_ubyte), ('root', wintypes.HANDLE),
                    ('name_length', wintypes.DWORD), ('name', ctypes.c_wchar * 1)]
    encoded = str(destination).encode('utf-16-le')
    if not encoded or len(encoded) > 65534:
        raise OSError('Invalid destination length')
    # Keep the filename NUL-terminated in addition to its explicit byte
    # length. Some Windows filesystems otherwise read beyond this buffer.
    buffer = ctypes.create_string_buffer(RenameInfo.name.offset + len(encoded) + 2)
    header = RenameInfo.from_buffer(buffer)
    header.replace = 0; header.root = None; header.name_length = len(encoded)
    ctypes.memmove(ctypes.addressof(buffer) + RenameInfo.name.offset, encoded, len(encoded))
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    if not kernel.SetFileInformationByHandle(msvcrt.get_osfhandle(fd), 3, buffer, len(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())


def open_or_create_private_partial(path: Path) -> int:
    """Open an ordinary single-link file for exclusive read, write and rename.

    The caller must hold and validate the containing directory and ancestors.
    Existing files are never truncated here.
    """
    if sys.platform != 'win32': raise OSError('Windows file primitive used on another platform')
    import msvcrt
    class FileInformation(ctypes.Structure):
        _fields_ = [('attributes', wintypes.DWORD), ('created', wintypes.FILETIME),
                    ('accessed', wintypes.FILETIME), ('written', wintypes.FILETIME),
                    ('volume', wintypes.DWORD), ('size_high', wintypes.DWORD),
                    ('size_low', wintypes.DWORD), ('links', wintypes.DWORD),
                    ('index_high', wintypes.DWORD), ('index_low', wintypes.DWORD)]
    kernel = ctypes.WinDLL('kernel32.dll', use_last_error=True, winmode=0x00000800)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileType.argtypes = [wintypes.HANDLE]; kernel.GetFileType.restype = wintypes.DWORD
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInformation)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]; kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(path), 0x80000000 | 0x40000000 | 0x00010000,
                                0, None, 4, 0x80 | 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value: raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = FileInformation()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if kernel.GetFileType(handle) != 1 or info.attributes & (0x10 | 0x400) or info.links != 1:
            raise OSError('Partial is not an ordinary single-link disk file')
        return msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle); raise


def open_existing_regular_file(path: Path, *, for_delete: bool = False, allow_writers: bool = False) -> int:
    """Open one ordinary single-link disk file, denying concurrent writes/deletes.

    Callers must separately secure the containing directory and its ancestors.
    """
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
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileType.argtypes = [wintypes.HANDLE]
    kernel.GetFileType.restype = wintypes.DWORD
    kernel.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInformation)]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    if for_delete and allow_writers:
        raise ValueError('Delete and writer sharing cannot be combined')
    # Allowing writers is reserved for a live SQLite snapshot. The handle
    # still denies delete sharing so the validated file cannot be replaced.
    sharing = 0x1 | (0x2 if allow_writers else 0)
    handle = kernel.CreateFileW(str(path), 0x80000000 | (0x00010000 if for_delete else 0), sharing, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = FileInformation()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if kernel.GetFileType(handle) != 1 or info.attributes & (0x10 | 0x400) or info.links != 1:
            raise OSError('Archive is not an ordinary single-link disk file')
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return fd


def delete_open_file_on_close(fd: int) -> None:
    """Mark the already-verified, delete-capable Windows handle for deletion."""
    if sys.platform != 'win32':
        raise OSError('Windows file primitive used on another platform')
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    delete = wintypes.BOOL(True)
    if not kernel.SetFileInformationByHandle(msvcrt.get_osfhandle(fd), 4, ctypes.byref(delete), ctypes.sizeof(delete)):
        raise ctypes.WinError(ctypes.get_last_error())
