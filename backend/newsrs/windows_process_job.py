"""Windows process-tree ownership for a future local audio supervisor.

The caller must keep a cooperative child waiting before assignment and may
release it only after ``assign`` succeeds. This coordinates processes; it is
not a sandbox for untrusted native code.
"""
import ctypes
from ctypes import wintypes
import subprocess
import sys


class _BasicLimits(ctypes.Structure):
    _fields_ = [('per_process_time', ctypes.c_int64), ('per_job_time', ctypes.c_int64),
                ('flags', wintypes.DWORD), ('minimum_working_set', ctypes.c_size_t),
                ('maximum_working_set', ctypes.c_size_t), ('active_process_limit', wintypes.DWORD),
                ('affinity', ctypes.c_size_t), ('priority_class', wintypes.DWORD),
                ('scheduling_class', wintypes.DWORD)]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ('read_operations', 'write_operations', 'other_operations',
               'read_bytes', 'write_bytes', 'other_bytes')]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [('basic', _BasicLimits), ('io', _IoCounters), ('process_memory', ctypes.c_size_t),
                ('job_memory', ctypes.c_size_t), ('peak_process_memory', ctypes.c_size_t),
                ('peak_job_memory', ctypes.c_size_t)]


class WindowsProcessJob:
    """Close the job to terminate its assigned cooperative process tree."""
    def __init__(self):
        if sys.platform != 'win32':
            raise OSError('Windows process job used on another platform')
        kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = kernel.CreateJobObjectW(None, None)
        if not handle: raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimits()
        limits.basic.flags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.get_last_error(); kernel.CloseHandle(handle)
            raise ctypes.WinError(error)
        self._kernel, self._handle = kernel, handle

    def assign(self, process):
        if self._handle is None or process.poll() is not None:
            raise OSError('Process job or child is no longer active')
        if not self._kernel.AssignProcessToJobObject(self._handle, int(process._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def start_cooperative(self, args, **options):
        """Assign a child before telling its cooperative launcher to start work.

        The launched program must wait for the exact binary line ``start\n``
        before starting any descendants. This is lifecycle coordination, not a
        restriction on a malicious or incorrectly written child.
        """
        if self._handle is None:
            raise OSError('Process job is no longer active')
        if any(name in options for name in ('stdin', 'text', 'encoding', 'errors', 'universal_newlines')):
            raise ValueError('The cooperative launcher requires a binary stdin pipe')
        child = subprocess.Popen(args, stdin=subprocess.PIPE, **options)
        try:
            self.assign(child)
            if child.stdin.write(b'start\n') != 6:
                raise OSError('Failed to release cooperative launcher')
            child.stdin.flush()
            return child
        except BaseException:
            try:
                if child.poll() is None:
                    try:
                        child.kill()
                    except ProcessLookupError:
                        pass
                child.wait(timeout=5)
            finally:
                for stream in (child.stdin, child.stdout, child.stderr):
                    if stream is not None:
                        stream.close()
            raise

    def close(self):
        if self._handle is not None:
            handle, self._handle = self._handle, None
            if not self._kernel.CloseHandle(handle):
                raise ctypes.WinError(ctypes.get_last_error())

    def __enter__(self): return self
    def __exit__(self, *_args): self.close()
