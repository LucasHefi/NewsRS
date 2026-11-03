import ctypes
import subprocess
from types import SimpleNamespace

import pytest

from newsrs import gpu_memory, music_supervisor
from newsrs.yue_worker import WorkerError


class Function:
    def __init__(self, callback):
        self.callback = callback
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.callback(*args)


def fake_library(total=8 * 1024**3, free=5 * 1024**3, init_status=0, memory_status=0):
    events = []
    def handle(index, out):
        assert index == 0
        ctypes.cast(out, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p(123)
        return 0
    def memory(device, out):
        assert device.value == 123
        values = ctypes.cast(out, ctypes.POINTER(gpu_memory.Memory)).contents
        values.total, values.free = total, free
        return memory_status
    library = SimpleNamespace(nvmlInit_v2=Function(lambda: init_status),
        nvmlShutdown=Function(lambda: events.append('shutdown') or 0),
        nvmlDeviceGetHandleByIndex_v2=Function(handle), nvmlDeviceGetMemoryInfo=Function(memory))
    return library, events


def test_nvml_queries_first_device_and_cleans_up(monkeypatch):
    library, events = fake_library()
    monkeypatch.setattr(gpu_memory.ctypes, 'CDLL', lambda path: library)
    assert gpu_memory.free_mib() == 5120
    assert events == ['shutdown']
    assert library.nvmlDeviceGetHandleByIndex_v2.argtypes[0] is ctypes.c_uint


@pytest.mark.parametrize('values', [dict(total=0), dict(total=1024, free=2048), dict(memory_status=1)])
def test_nvml_invalid_or_failed_read_is_not_treated_as_free_memory(monkeypatch, values):
    library, events = fake_library(**values)
    monkeypatch.setattr(gpu_memory.ctypes, 'CDLL', lambda path: library)
    with pytest.raises(RuntimeError): gpu_memory.free_mib()
    assert events == ['shutdown']


def test_nvml_initialization_failure_does_not_report_memory(monkeypatch):
    library, events = fake_library(init_status=1)
    monkeypatch.setattr(gpu_memory.ctypes, 'CDLL', lambda path: library)
    with pytest.raises(RuntimeError): gpu_memory.free_mib()
    assert events == []


def test_missing_nvml_library_does_not_report_memory(monkeypatch):
    def missing(_path): raise OSError('library unavailable')
    monkeypatch.setattr(gpu_memory.ctypes, 'CDLL', missing)
    with pytest.raises(OSError): gpu_memory.free_mib()


def test_worker_uses_bounded_nvml_child_only_when_nvidia_smi_missing(monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        if len(calls) == 1: raise FileNotFoundError()
        return SimpleNamespace(stdout='5120\n')
    monkeypatch.setattr(music_supervisor.subprocess, 'run', run)
    assert music_supervisor._gpu_free_mib() == 5120
    assert len(calls) == 2 and calls[1][0][1:3] == ['-I', '-S']
    assert all(call[1]['timeout'] == 5 and call[1]['check'] for call in calls)


def test_worker_prefers_nvidia_smi_and_rejects_invalid_values(monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(stdout='4096\n2048\n')
    monkeypatch.setattr(music_supervisor.subprocess, 'run', run)
    assert music_supervisor._gpu_free_mib() == 4096 and len(calls) == 1
    for value in ('-1', 'not available', '١٢', '9' * 13, ''):
        monkeypatch.setattr(music_supervisor.subprocess, 'run', lambda *a, **kw: SimpleNamespace(stdout=value))
        with pytest.raises(WorkerError): music_supervisor._gpu_free_mib()


def test_nvml_timeout_does_not_turn_into_usable_memory(monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        if len(calls) == 1: raise FileNotFoundError()
        raise subprocess.TimeoutExpired(command, kwargs['timeout'])
    monkeypatch.setattr(music_supervisor.subprocess, 'run', run)
    with pytest.raises(subprocess.TimeoutExpired): music_supervisor._gpu_free_mib()
    assert len(calls) == 2


def test_nvidia_smi_failure_is_not_silently_retried_with_different_backend(monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(music_supervisor.subprocess, 'run', run)
    with pytest.raises(subprocess.CalledProcessError): music_supervisor._gpu_free_mib()
    assert len(calls) == 1
