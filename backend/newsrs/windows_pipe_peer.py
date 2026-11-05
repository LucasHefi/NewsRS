"""Match a Windows named-pipe peer to an already-held live process handle.

The owner must retain the original process handle throughout use of the pipe.
This check is only one part of the transport's security, not a sandbox, an ACL,
or proof of the executable or its descendants. Handles must not be closed from
another thread during this call.
"""
import ctypes
from ctypes import wintypes
import sys


class PipePeerError(OSError):
    """The connected pipe peer is not the expected live process."""


def require_pipe_peer(pipe_handle: int, process_handle: int, *, peer: str) -> None:
    if sys.platform != 'win32':
        raise OSError('Windows pipe identity used on another platform')
    if peer not in ('client', 'server'):
        raise ValueError('Unknown pipe peer')
    if type(pipe_handle) is not int or not pipe_handle or type(process_handle) is not int or not process_handle:
        raise ValueError('Valid open Windows handles are required')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetProcessId.argtypes = [wintypes.HANDLE]
    kernel.GetProcessId.restype = wintypes.DWORD
    function = getattr(kernel, 'GetNamedPipeClientProcessId' if peer == 'client' else 'GetNamedPipeServerProcessId')
    function.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
    function.restype = wintypes.BOOL

    def require_alive():
        result = kernel.WaitForSingleObject(process_handle, 0)
        if result == 258:  # WAIT_TIMEOUT: the held process is still running.
            return
        if result == 0:  # WAIT_OBJECT_0: a terminated process must not be trusted.
            raise PipePeerError('Expected pipe peer has exited')
        if result == 0xffffffff:
            raise ctypes.WinError(ctypes.get_last_error())
        raise PipePeerError('Cannot determine pipe peer state')

    require_alive()
    expected = kernel.GetProcessId(process_handle)
    if not expected:
        raise ctypes.WinError(ctypes.get_last_error())
    actual = wintypes.ULONG()
    if not function(pipe_handle, ctypes.byref(actual)):
        raise ctypes.WinError(ctypes.get_last_error())
    if actual.value != expected:
        raise PipePeerError('Unexpected pipe peer')
    require_alive()
