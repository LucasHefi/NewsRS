"""Query one NVIDIA GPU with NVML in a short-lived helper process."""
import ctypes
import sys


class Memory(ctypes.Structure):
    _fields_ = [('total', ctypes.c_ulonglong), ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]


def free_mib() -> int:
    lib = ctypes.CDLL('libnvidia-ml.so.1')
    init = lib.nvmlInit_v2
    init.argtypes = []; init.restype = ctypes.c_int
    shutdown = lib.nvmlShutdown
    shutdown.argtypes = []; shutdown.restype = ctypes.c_int
    handle_by_index = lib.nvmlDeviceGetHandleByIndex_v2
    handle_by_index.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]; handle_by_index.restype = ctypes.c_int
    memory_info = lib.nvmlDeviceGetMemoryInfo
    memory_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(Memory)]; memory_info.restype = ctypes.c_int
    if init() != 0:
        raise RuntimeError('NVML initialization failed')
    try:
        device = ctypes.c_void_p()
        memory = Memory()
        if handle_by_index(0, ctypes.byref(device)) != 0 or memory_info(device, ctypes.byref(memory)) != 0:
            raise RuntimeError('NVML memory query failed')
        if memory.total == 0 or memory.free > memory.total:
            raise RuntimeError('Invalid NVML memory values')
        return memory.free // (1024 * 1024)
    finally:
        shutdown()


if __name__ == '__main__':
    try:
        print(free_mib())
    except Exception:
        # The caller receives only a failure, never driver or environment text.
        sys.exit(1)
