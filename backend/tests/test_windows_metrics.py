import ctypes
import subprocess
from types import SimpleNamespace

import pytest

from newsrs import system_metrics as system, windows_metrics as windows


class Function:
    def __init__(self, function): self.function = function
    def __call__(self, *args): return self.function(*args)


def set_filetime(pointer, ticks):
    value = ctypes.cast(pointer, ctypes.POINTER(windows.FileTime)).contents
    value.low = ticks & 0xffffffff; value.high = ticks >> 32


def test_cpu_counts_idle_only_once_and_invalid_is_unknown(monkeypatch):
    def sample(idle, system, user):
        set_filetime(idle, 50); set_filetime(system, 100); set_filetime(user, 150)
        return 1
    monkeypatch.setattr(windows, '_library', lambda _: SimpleNamespace(GetSystemTimes=Function(sample)))
    assert windows.cpu_times() == (250, 50)
    assert system.cpu_percent((250, 50), (450, 100)) == 75
    def invalid(idle, system, user):
        set_filetime(idle, 200); set_filetime(system, 10); set_filetime(user, 20); return 1
    monkeypatch.setattr(windows, '_library', lambda _: SimpleNamespace(GetSystemTimes=Function(invalid)))
    assert windows.cpu_times() is None
    monkeypatch.setattr(windows, '_library', lambda _: SimpleNamespace(GetSystemTimes=Function(lambda *_: 0)))
    assert windows.cpu_times() is None


def test_memory_checks_documented_structure_and_unknown_values(monkeypatch):
    def sample(pointer):
        value = ctypes.cast(pointer, ctypes.POINTER(windows.MemoryStatus)).contents
        assert value.length == ctypes.sizeof(windows.MemoryStatus) == 64
        value.total_physical = 2048; value.available_physical = 512
        return 1
    monkeypatch.setattr(windows, '_library', lambda _: SimpleNamespace(GlobalMemoryStatusEx=Function(sample)))
    assert windows.memory() == {'total_bytes': 2048, 'available_bytes': 512, 'used_estimate_bytes': 1536}
    def invalid(pointer):
        value = ctypes.cast(pointer, ctypes.POINTER(windows.MemoryStatus)).contents
        value.total_physical = 1; value.available_physical = 2; return 1
    monkeypatch.setattr(windows, '_library', lambda _: SimpleNamespace(GlobalMemoryStatusEx=Function(invalid)))
    assert windows.memory() is None
    monkeypatch.setattr(windows, '_library', lambda _: SimpleNamespace(GlobalMemoryStatusEx=Function(lambda *_: 0)))
    assert windows.memory() is None


def make_table(rows):
    class Table(ctypes.Structure):
        _fields_ = [('count', windows.DWORD), ('rows', windows.InterfaceRow * len(rows))]
    table = Table(); table.count = len(rows)
    for index, (number, kind, name, incoming, outgoing) in enumerate(rows):
        row = table.rows[index]; row.index = number; row.type = kind
        encoded = name.encode('utf-16-le', 'surrogatepass')
        for position in range(0, len(encoded), 2):
            row.alias[position // 2] = int.from_bytes(encoded[position:position + 2], 'little')
        row.in_octets = incoming; row.out_octets = outgoing
    return table


def fake_network(monkeypatch, table, status=0):
    freed = []
    def get(pointer):
        target = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(windows.InterfaceTable)))
        target[0] = ctypes.cast(ctypes.pointer(table), ctypes.POINTER(windows.InterfaceTable))
        return status
    library = SimpleNamespace(GetIfTable2=Function(get), FreeMibTable=Function(lambda ptr: freed.append(bool(ptr))))
    monkeypatch.setattr(windows, '_library', lambda _: library)
    return freed


def test_network_reads_64bit_counters_excludes_loopback_and_frees(monkeypatch):
    assert ctypes.sizeof(windows.InterfaceRow) == 1352
    assert windows.InterfaceRow.in_octets.offset == 1208 and windows.InterfaceRow.out_octets.offset == 1280
    assert windows.InterfaceTable.rows.offset == 8
    table = make_table([(4, 6, 'Síť 🎵', 2**33, 2**34), (2, 24, 'Loopback', 10, 20),
                        (9, 6, 'Síť 🎵', 300, 400)])
    freed = fake_network(monkeypatch, table)
    assert windows.network() == {'Síť 🎵 (4)': (2**33, 2**34), 'Síť 🎵 (9)': (300, 400)}
    assert freed == [True]


@pytest.mark.parametrize('case', ['duplicate', 'invalid_alias', 'too_many', 'api_error'])
def test_network_rejects_bad_or_incomplete_data_and_frees(monkeypatch, case):
    rows = [(4, 6, '\ud800' if case == 'invalid_alias' else 'Síť', 1, 2)]
    if case == 'duplicate': rows.append((4, 6, 'jiná', 3, 4))
    table = make_table(rows)
    if case == 'too_many': table.count = 257
    freed = fake_network(monkeypatch, table, status=1 if case == 'api_error' else 0)
    assert windows.network() is None and freed == [True]


def test_gpu_executable_uses_only_system_and_known_program_files(tmp_path, monkeypatch):
    system_dir = tmp_path / 'system'; system_dir.mkdir()
    program = tmp_path / 'Program Files'; (program / 'NVIDIA Corporation' / 'NVSMI').mkdir(parents=True)
    executable = program / 'NVIDIA Corporation' / 'NVSMI' / 'nvidia-smi.exe'
    executable.write_text('fixture')
    monkeypatch.setattr(windows, 'system_directory', lambda: system_dir)
    monkeypatch.setattr(windows, 'program_files', lambda: program)
    assert windows.nvidia_smi() == executable
    system_executable = system_dir / 'nvidia-smi.exe'; system_executable.write_text('fixture')
    assert windows.nvidia_smi() == system_executable
    system_executable.unlink(); executable.unlink()
    assert windows.nvidia_smi() is None


def test_gpu_subprocess_is_windowless_and_does_not_use_user_path(tmp_path, monkeypatch):
    system_dir = tmp_path / 'Windows' / 'System32'; system_dir.mkdir(parents=True)
    executable = tmp_path / 'Program Files' / 'nvidia-smi.exe'; executable.parent.mkdir(); executable.touch()
    monkeypatch.setattr(system, 'sys', SimpleNamespace(platform='win32'))
    monkeypatch.setattr(windows, 'system_directory', lambda: system_dir)
    monkeypatch.setattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000, raising=False)
    calls = []
    def run(args, **kwargs):
        calls.append((args, kwargs)); return subprocess.CompletedProcess(args, 0, b'0, GPU, 20, 512, 8192, 49\n')
    monkeypatch.setattr(system.subprocess, 'run', run)
    assert system.read_gpus(executable)[0]['name'] == 'GPU'
    assert calls[0][1]['env'] == {'SystemRoot': str(system_dir.parent), 'PATH': str(system_dir)}
    assert calls[0][1]['creationflags'] == 0x08000000 and calls[0][1]['timeout'] == 2


def test_windows_collect_preserves_unknowns_and_separate_interfaces(monkeypatch):
    cpus = iter([(100, 20), (200, 45)])
    networks = iter([{'Síť (1)': (100, 200)}, {'Síť (1)': (400, 800)}])
    times = iter([1.0, 2.0])
    monkeypatch.setattr(windows, 'nvidia_smi', lambda: None)
    monkeypatch.setattr(windows, 'cpu_times', lambda: next(cpus))
    monkeypatch.setattr(windows, 'network', lambda: next(networks))
    monkeypatch.setattr(windows, 'memory', lambda: None)
    monkeypatch.setattr(system, 'time', SimpleNamespace(sleep=lambda _: None, monotonic=lambda: next(times)))
    result = system.collect_windows()
    assert result['cpu']['utilization_percent'] == 75.0
    assert result['memory']['values'] is None and result['gpu']['devices'] is None
    assert result['network']['interfaces'] == [{'interface': 'Síť (1)', 'receive_bytes_per_second': 300, 'send_bytes_per_second': 600}]
    assert result['thermal']['sensors'] is None


def test_unavailable_windows_apis_are_not_zero(monkeypatch):
    def unavailable(_): raise OSError('unavailable')
    monkeypatch.setattr(windows, '_library', unavailable)
    assert windows.cpu_times() is None and windows.memory() is None and windows.network() is None
