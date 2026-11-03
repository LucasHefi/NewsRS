"""Read-only Windows telemetry from documented system APIs.

The module imports on other platforms for tests, but never loads Windows DLLs
there. Names and counters describe the local machine, not NewsRS traffic.
"""
import ctypes
from pathlib import Path
import sys

DWORD = ctypes.c_uint32
UINT64 = ctypes.c_uint64
BOOL = ctypes.c_int32


class FileTime(ctypes.Structure):
    _fields_ = [('low', DWORD), ('high', DWORD)]


class MemoryStatus(ctypes.Structure):
    _fields_ = [('length', DWORD), ('load', DWORD), ('total_physical', UINT64),
                ('available_physical', UINT64), ('total_page', UINT64), ('available_page', UINT64),
                ('total_virtual', UINT64), ('available_virtual', UINT64), ('available_extended', UINT64)]


class Guid(ctypes.Structure):
    _fields_ = [('data1', DWORD), ('data2', ctypes.c_uint16), ('data3', ctypes.c_uint16), ('data4', ctypes.c_ubyte * 8)]


class InterfaceRow(ctypes.Structure):
    # MIB_IF_ROW2, including padding supplied by ctypes for the Windows ABI.
    _fields_ = [('luid', UINT64), ('index', DWORD), ('guid', Guid), ('alias', ctypes.c_uint16 * 257),
                ('description', ctypes.c_uint16 * 257), ('address_length', DWORD),
                ('physical_address', ctypes.c_ubyte * 32), ('permanent_address', ctypes.c_ubyte * 32),
                ('mtu', DWORD), ('type', DWORD), ('tunnel_type', ctypes.c_int32), ('media_type', ctypes.c_int32),
                ('physical_medium_type', ctypes.c_int32), ('access_type', ctypes.c_int32),
                ('direction_type', ctypes.c_int32), ('flags', ctypes.c_ubyte), ('oper_status', ctypes.c_int32),
                ('admin_status', ctypes.c_int32), ('media_connect_state', ctypes.c_int32), ('network_guid', Guid),
                ('connection_type', ctypes.c_int32), ('transmit_link_speed', UINT64), ('receive_link_speed', UINT64),
                ('in_octets', UINT64), ('in_unicast', UINT64), ('in_nonunicast', UINT64), ('in_discards', UINT64),
                ('in_errors', UINT64), ('in_unknown', UINT64), ('in_unicast_octets', UINT64),
                ('in_multicast_octets', UINT64), ('in_broadcast_octets', UINT64), ('out_octets', UINT64),
                ('out_unicast', UINT64), ('out_nonunicast', UINT64), ('out_discards', UINT64), ('out_errors', UINT64),
                ('out_unicast_octets', UINT64), ('out_multicast_octets', UINT64), ('out_broadcast_octets', UINT64),
                ('out_queue_length', UINT64)]


class InterfaceTable(ctypes.Structure):
    _fields_ = [('count', DWORD), ('rows', InterfaceRow * 1)]


def _library(name):
    if sys.platform != 'win32':
        raise OSError('Windows APIs are unavailable')
    # Do not search the current directory or PATH for a DLL.
    return ctypes.WinDLL(name, use_last_error=True, winmode=0x00000800)  # LOAD_LIBRARY_SEARCH_SYSTEM32


def _filetime(value):
    return (value.high << 32) | value.low


def cpu_times():
    try:
        kernel = _library('kernel32.dll')
        function = kernel.GetSystemTimes
        function.argtypes = [ctypes.POINTER(FileTime)] * 3; function.restype = BOOL
        idle, system, user = FileTime(), FileTime(), FileTime()
        if not function(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)):
            return None
        idle_value, system_value, user_value = map(_filetime, (idle, system, user))
        total = system_value + user_value  # Kernel time already contains idle.
        return (total, idle_value) if idle_value <= total else None
    except (OSError, AttributeError, ValueError, OverflowError):
        return None


def memory():
    try:
        kernel = _library('kernel32.dll')
        function = kernel.GlobalMemoryStatusEx
        function.argtypes = [ctypes.POINTER(MemoryStatus)]; function.restype = BOOL
        value = MemoryStatus(); value.length = ctypes.sizeof(value)
        if not function(ctypes.byref(value)):
            return None
        total, available = value.total_physical, value.available_physical
        if total <= 0 or available > total:
            return None
        return {'total_bytes': total, 'available_bytes': available, 'used_estimate_bytes': total - available}
    except (OSError, AttributeError, ValueError, OverflowError):
        return None


def network():
    table = ctypes.POINTER(InterfaceTable)()
    try:
        library = _library('iphlpapi.dll')
        get = library.GetIfTable2
        get.argtypes = [ctypes.POINTER(ctypes.POINTER(InterfaceTable))]; get.restype = DWORD
        free = library.FreeMibTable
        free.argtypes = [ctypes.c_void_p]; free.restype = None
        if get(ctypes.byref(table)) != 0 or not table:
            return None
        if table.contents.count > 256:
            return None
        address = ctypes.addressof(table.contents) + InterfaceTable.rows.offset
        result = {}; seen = set()
        for index in range(table.contents.count):
            row = ctypes.cast(address + index * ctypes.sizeof(InterfaceRow), ctypes.POINTER(InterfaceRow)).contents
            if row.type == 24:  # IF_TYPE_SOFTWARE_LOOPBACK
                continue
            if row.index in seen:
                return None
            seen.add(row.index)
            end = next((i for i, value in enumerate(row.alias) if value == 0), len(row.alias))
            alias = bytes(row.alias)[:end * 2].decode('utf-16-le', 'strict').strip()
            if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in alias):
                return None
            label = f'{alias[:160] or "Rozhraní"} ({row.index})'
            result[label] = (row.in_octets, row.out_octets)
        return result
    except (OSError, AttributeError, ValueError, OverflowError, UnicodeError):
        return None
    finally:
        if table:
            free(table)


def system_directory():
    try:
        kernel = _library('kernel32.dll')
        function = kernel.GetSystemDirectoryW
        function.argtypes = [ctypes.c_wchar_p, DWORD]; function.restype = DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = function(buffer, len(buffer))
        if not 0 < length < len(buffer):
            return None
        directory = Path(buffer.value)
        if not directory.is_absolute():
            return None
        return directory
    except (OSError, AttributeError, ValueError, OverflowError):
        return None


def program_files():
    pointer = ctypes.c_void_p()
    try:
        shell = _library('shell32.dll'); ole = _library('ole32.dll')
        get = shell.SHGetKnownFolderPath
        get.argtypes = [ctypes.POINTER(Guid), DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        get.restype = ctypes.c_int32
        free = ole.CoTaskMemFree; free.argtypes = [ctypes.c_void_p]; free.restype = None
        folder_id = Guid(0x905e63b6, 0xc1bf, 0x494e, (ctypes.c_ubyte * 8)(0xb2, 0x9c, 0x65, 0xb7, 0x32, 0xd3, 0xd2, 0x1a))
        if get(ctypes.byref(folder_id), 0, None, ctypes.byref(pointer)) != 0 or not pointer:
            return None
        value = ctypes.wstring_at(pointer)
        result = Path(value)
        return result if result.is_absolute() else None
    except (OSError, AttributeError, ValueError, OverflowError):
        return None
    finally:
        if pointer:
            free(pointer)


def nvidia_smi():
    """Only consider NVIDIA's executable at fixed Windows system locations."""
    system = system_directory()
    program = program_files()
    for executable in ((system / 'nvidia-smi.exe') if system else None,
                       (program / 'NVIDIA Corporation' / 'NVSMI' / 'nvidia-smi.exe') if program else None):
        if executable is not None and executable.is_file():
            return executable
    return None
