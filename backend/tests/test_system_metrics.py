from concurrent.futures import ThreadPoolExecutor
import subprocess
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs import system_metrics as m


def test_cpu_counts_idle_iowait_and_ignores_duplicate_guest():
    first = m.parse_cpu('cpu 100 10 20 100 20 5 5 10 80 1\ncpu0 1 2 3')
    second = m.parse_cpu('cpu 120 10 30 140 30 10 10 10 100 1')
    assert first == (270, 120) and second == (360, 170)
    assert m.cpu_percent(first, second) == 44.4
    assert m.cpu_percent(first, first) is None
    assert m.cpu_percent((100, 50), (120, 49)) is None
    assert m.parse_cpu('cpu bogus 1 2 3') is None
    assert m.parse_cpu('cpu0 1 2 3 4') is None


def test_memory_available_is_estimate_and_missing_is_not_zero():
    assert m.parse_memory('MemTotal: 1000 kB\nMemAvailable: 400 kB\n') == {
        'total_bytes': 1024000, 'available_bytes': 409600, 'used_estimate_bytes': 614400}
    for raw in (None, '', 'MemTotal: 1000 kB\n', 'MemTotal: 2 kB\nMemAvailable: 3 kB',
                'MemTotal: 0 kB\nMemAvailable: 0 kB', 'MemTotal: 1 MB\nMemAvailable: 1 kB'):
        assert m.parse_memory(raw) is None


HEADER = 'Inter-| Receive | Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\n'
def network_line(name, received, sent):
    return f'{name}: {received} 0 0 0 0 0 0 0 {sent} 0 0 0 0 0 0 0\n'


def test_network_rates_separate_interfaces_and_handle_resets_and_missing():
    first = m.parse_network(HEADER + network_line('lo', 10, 20) + network_line('eth0', 1000, 800) + network_line('vpn0', 400, 500))
    second = m.parse_network(HEADER + network_line('eth0', 1200, 700) + network_line('new0', 30, 40))
    result = {item['interface']: item for item in m.network_rates(first, second, 2)}
    assert 'lo' not in result
    assert result['eth0']['receive_bytes_per_second'] == 100 and result['eth0']['send_bytes_per_second'] is None
    assert result['new0']['receive_bytes_per_second'] is None and result['vpn0']['send_bytes_per_second'] is None
    assert m.parse_network('broken') is None and m.network_rates(None, second, 1) is None
    assert m.network_rates(first, second, 0) is None
    many_first = {f'bridge{i:02}': (0, 0) for i in range(40)} | {'wifi0': (0, 0)}
    many_second = many_first | {'wifi0': (1000, 2000)}
    assert m.network_rates(many_first, many_second, 1)[0]['interface'] == 'wifi0'
    assert len(m.network_rates(many_first, many_second, 1)) == 32


def test_gpu_parser_keeps_partial_and_rejects_malformed_values():
    result = m.parse_gpus('0, NVIDIA Example, 35, 512, 8192, 52\n1, Second, N/A, N/A, 4096, N/A\n')
    assert len(result) == 2 and result[0]['utilization_percent'] == 35
    assert result[0]['memory_used_bytes'] == 512 * 1024**2
    assert result[1]['utilization_percent'] is None and result[1]['temperature_celsius'] is None
    assert m.parse_gpus('0, Name, 1, 2, 3') is None
    assert m.parse_gpus('0, Name, 1, 2, 3, 4\n0, Dup, 1, 2, 3, 4') is None
    assert m.parse_gpus('') is None


def test_gpu_command_is_read_only_absolute_bounded_and_timeout_is_unavailable(monkeypatch):
    calls = []
    monkeypatch.setattr(m.Path, 'is_file', lambda _: True)
    def run(args, **kwargs):
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, b'0, GPU, 20, 512, 8192, 49\n')
    monkeypatch.setattr(m.subprocess, 'run', run)
    assert m.read_gpus()[0]['name'] == 'GPU'
    assert calls[0][0][0] == '/usr/bin/nvidia-smi' and calls[0][1]['timeout'] == 2
    assert calls[0][0][1].startswith('--query-gpu=') and calls[0][0][2] == '--format=csv,noheader,nounits'
    def fail(*args, **kwargs): raise subprocess.TimeoutExpired('nvidia-smi', 2)
    monkeypatch.setattr(m.subprocess, 'run', fail)
    assert m.read_gpus() is None


def test_thermal_reports_only_valid_readings(tmp_path, monkeypatch):
    first = tmp_path / 'thermal_zone0'; first.mkdir()
    (first / 'type').write_text('cpu-thermal\n'); (first / 'temp').write_text('51234\n')
    bad = tmp_path / 'thermal_zone1'; bad.mkdir()
    (bad / 'type').write_text('unknown'); (bad / 'temp').write_text('999999')
    monkeypatch.setattr(m, 'THERMAL', tmp_path)
    assert m.read_thermal() == ([{'sensor': 'cpu-thermal', 'temperature_celsius': 51.2}], False)
    for index in range(2, 66):
        (tmp_path / f'thermal_zone{index}').mkdir()
    assert m.read_thermal()[1] is True


def test_collector_coalesces_concurrent_requests(monkeypatch):
    calls = []
    def collect():
        calls.append(1); time.sleep(0.05); return {'observed_at': 'test'}
    monkeypatch.setattr(m, 'collect', collect)
    collector = m.Collector()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: collector.get(), range(8)))
    assert len(calls) == 1 and all(result == {'observed_at': 'test'} for result in results)


def test_collector_resamples_after_suspend_or_clock_jump(monkeypatch):
    clocks={'monotonic':100.0,'wall':1000.0}; calls=[]
    monkeypatch.setattr(m, 'time', SimpleNamespace(monotonic=lambda:clocks['monotonic'],time=lambda:clocks['wall']))
    def collect():
        calls.append(1); return {'observed_at':f'sample-{len(calls)}','gpu':{}}
    monkeypatch.setattr(m,'collect',collect)
    collector=m.Collector()
    assert collector.get()['observed_at']=='sample-1'
    clocks['wall']+=3600  # monotonic may not advance while the host sleeps
    assert collector.get()['observed_at']=='sample-2'
    clocks['wall']-=7200
    assert collector.get()['observed_at']=='sample-3'
    assert collector.get()['observed_at']=='sample-3'


def test_collection_assembles_independent_samples_and_unknown_gpu(monkeypatch):
    cpu = iter(['cpu 100 0 0 100 0 0 0 0', 'cpu 120 0 0 120 0 0 0 0'])
    network = iter([HEADER + network_line('eth0', 100, 200), HEADER + network_line('eth0', 300, 600)])
    def read(path, maximum=1024 * 1024):
        if path == m.PROC / 'stat': return next(cpu)
        if path == m.PROC / 'net/dev': return next(network)
        if path == m.PROC / 'meminfo': return 'MemTotal: 1000 kB\nMemAvailable: 400 kB\n'
        raise AssertionError('unexpected path')
    times = iter([10.0, 10.5])
    monkeypatch.setattr(m, '_read', read)
    monkeypatch.setattr(m, 'read_gpus', lambda: None)
    monkeypatch.setattr(m, 'read_thermal', lambda: ([], True))
    monkeypatch.setattr(m, 'time', SimpleNamespace(sleep=lambda _: None, monotonic=lambda: next(times)))
    result = m.collect()
    assert result['cpu']['utilization_percent'] == 50
    assert result['memory']['values']['used_estimate_bytes'] == 614400
    assert result['gpu']['devices'] is None and result['thermal']['truncated'] is True
    assert result['network']['interfaces'][0]['send_bytes_per_second'] == 800


def test_metrics_endpoint_returns_sample_and_forbids_cache(monkeypatch):
    expected = {'observed_at': '2026-11-02T00:00:00+00:00', 'cpu': {'utilization_percent': None}}
    monkeypatch.setattr(m.collector, 'get', lambda: expected)
    response = TestClient(app).get('/api/v1/system/metrics')
    assert response.status_code == 200 and response.json() == expected
    assert response.headers['cache-control'] == 'no-store'
