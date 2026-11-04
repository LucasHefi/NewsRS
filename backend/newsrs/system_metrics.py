"""Bounded, read-only system telemetry. Unavailable values remain null."""
from datetime import datetime, timezone
import csv
from io import StringIO
import math
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock
import time
from typing import Any

from fastapi import APIRouter, Response

router = APIRouter(prefix='/api/v1/system', tags=['system'])
PROC = Path('/proc')
THERMAL = Path('/sys/class/thermal')
NVIDIA_SMI = Path('/usr/bin/nvidia-smi')
SAMPLE_SECONDS = 0.3
CACHE_SECONDS = 4.0


def _read(path: Path, maximum: int = 1024 * 1024) -> str | None:
    try:
        with path.open('r', encoding='utf-8', errors='strict') as source:
            value = source.read(maximum + 1)
        return value if len(value) <= maximum else None
    except (OSError, UnicodeError, ValueError):
        return None


def parse_cpu(raw: str | None) -> tuple[int, int] | None:
    if not raw: return None
    first = raw.splitlines()[0].split()
    if first[0:1] != ['cpu'] or len(first) < 5: return None
    try:
        fields = [int(x) for x in first[1:9]]
        if any(x < 0 for x in fields): return None
        # Guest counters (later fields) are already included in user/nice.
        idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
        return sum(fields), idle
    except ValueError:
        return None


def cpu_percent(first: tuple[int, int] | None, second: tuple[int, int] | None) -> float | None:
    if first is None or second is None: return None
    total, idle = second[0] - first[0], second[1] - first[1]
    if total <= 0 or idle < 0 or idle > total: return None
    return round(100 * (total - idle) / total, 1)


def parse_memory(raw: str | None) -> dict[str, int] | None:
    if not raw: return None
    values = {}
    for line in raw.splitlines():
        name, separator, data = line.partition(':')
        if separator and name in {'MemTotal', 'MemAvailable'}:
            parts = data.split()
            if len(parts) != 2 or parts[1] != 'kB': return None
            try: values[name] = int(parts[0]) * 1024
            except ValueError: return None
    total, available = values.get('MemTotal'), values.get('MemAvailable')
    if total is None or available is None or total <= 0 or not 0 <= available <= total: return None
    return {'total_bytes': total, 'available_bytes': available, 'used_estimate_bytes': total - available}


def parse_network(raw: str | None) -> dict[str, tuple[int, int]] | None:
    if raw is None: return None
    lines = raw.splitlines()
    if len(lines) < 2 or 'Inter-' not in lines[0] or 'face' not in lines[1]: return None
    result = {}
    for line in lines[2:]:
        name, sep, data = line.partition(':')
        name = name.strip()
        if not sep or not name or name == 'lo' or len(name) > 64: continue
        fields = data.split()
        if len(fields) < 16: return None
        try: received, sent = int(fields[0]), int(fields[8])
        except ValueError: return None
        if received < 0 or sent < 0 or name in result: return None
        result[name] = (received, sent)
        if len(result) > 256: return None
    return result


def network_rates(first: dict | None, second: dict | None, seconds: float) -> list[dict] | None:
    if first is None or second is None or not math.isfinite(seconds) or seconds <= 0: return None
    result = []
    for name in first.keys() | second.keys():
        old, new = first.get(name), second.get(name)
        rx = tx = None
        if old is not None and new is not None:
            if new[0] >= old[0]: rx = round((new[0] - old[0]) / seconds)
            if new[1] >= old[1]: tx = round((new[1] - old[1]) / seconds)
        result.append({'interface': name, 'receive_bytes_per_second': rx, 'send_bytes_per_second': tx})
    # Interfaces are shown separately: no false total across bridges/VPNs.
    # Busy interfaces first prevents virtual bridges from hiding active devices.
    def sort_key(item):
        known = [value for value in (item['receive_bytes_per_second'], item['send_bytes_per_second']) if value is not None]
        return (-sum(known) if known else 1, item['interface'])
    result.sort(key=sort_key)
    return result[:32]


def _bounded_number(raw: str, minimum: float, maximum: float) -> float | None:
    try:
        value = float(raw)
        return value if math.isfinite(value) and minimum <= value <= maximum else None
    except ValueError:
        return None


def parse_gpus(raw: str) -> list[dict] | None:
    if len(raw) > 65536: return None
    try:
        rows = list(csv.reader(StringIO(raw), skipinitialspace=True))
        if not rows or len(rows) > 32: return None
        devices = []
        indices = set()
        for row in rows:
            if len(row) != 6: return None
            index = _bounded_number(row[0], 0, 1024)
            name = row[1].strip()
            if index is None or int(index) != index or int(index) in indices or not name or len(name) > 200: return None
            if any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in name): return None
            index = int(index); indices.add(index)
            util = _bounded_number(row[2], 0, 100)
            used = _bounded_number(row[3], 0, 10**9)
            total = _bounded_number(row[4], 0, 10**9)
            temperature = _bounded_number(row[5], -40, 150)
            devices.append({'index': index, 'name': name, 'utilization_percent': util,
                'memory_used_bytes': int(used * 1024 * 1024) if used is not None else None,
                'memory_total_bytes': int(total * 1024 * 1024) if total and total > 0 else None,
                'temperature_celsius': temperature})
        return devices
    except (csv.Error, OverflowError):
        return None


def read_gpu_csv(executable: Path | None = None) -> str | None:
    executable = executable or NVIDIA_SMI
    try:
        if not executable.is_file(): return None
        if sys.platform == 'win32':
            from newsrs.windows_metrics import system_directory
            directory = system_directory()
            if directory is None: return None
            environment = {'SystemRoot': str(directory.parent), 'PATH': str(directory)}
            options = {'creationflags': subprocess.CREATE_NO_WINDOW}
        else:
            environment = {'LC_ALL': 'C', 'PATH': '/usr/bin:/bin'}
            options = {}
        result = subprocess.run([str(executable), '--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu',
            '--format=csv,noheader,nounits'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=2, check=False, env=environment, **options)
        if result.returncode or len(result.stdout) > 65536: return None
        return result.stdout.decode('utf-8', 'strict')
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None


def read_gpus(executable: Path | None = None) -> list[dict] | None:
    raw = read_gpu_csv(executable)
    return parse_gpus(raw) if raw is not None else None


def read_thermal() -> tuple[list[dict] | None, bool]:
    try:
        if not THERMAL.is_dir(): return None, False
        paths = sorted(THERMAL.glob('thermal_zone*'))[:65]
        truncated = len(paths) > 64
        sensors = []
        for path in paths[:64]:
            kind = _read(path / 'type', 128)
            raw = _read(path / 'temp', 128)
            if kind is None or raw is None: continue
            kind = kind.strip()
            value = _bounded_number(raw.strip(), -40000, 150000)
            if not kind or len(kind) > 128 or value is None or any(ord(c) < 32 for c in kind): continue
            sensors.append({'sensor': kind, 'temperature_celsius': round(value / 1000, 1)})
        return sensors, truncated
    except OSError:
        return None, False


def collect() -> dict[str, Any]:
    if sys.platform == 'win32':
        return collect_windows()
    # NVIDIA is sampled first so the timestamp following the CPU window is close
    # to both measurements; driver absence is a normal unavailable result.
    gpus = read_gpus()
    gpu = {'devices': gpus, 'source': 'nvidia-smi'}
    if (gpus is None and Path('/.flatpak-info').is_file()
            and os.environ.get('NEWSRS_MUSIC_WORKER_MODE') == 'external'):
        from newsrs.db import default_database_path
        from newsrs.music_watch_gpu import observe_gpu
        measured = observe_gpu(default_database_path().parent)
        if measured is not None:
            gpu = {'devices': measured['devices'], 'source': 'samostatný hudební dohled · nvidia-smi',
                   'observed_at': measured['observed_at']}
    first_cpu = parse_cpu(_read(PROC / 'stat'))
    first_network = parse_network(_read(PROC / 'net/dev'))
    start = time.monotonic()
    time.sleep(SAMPLE_SECONDS)
    second_cpu = parse_cpu(_read(PROC / 'stat'))
    second_network = parse_network(_read(PROC / 'net/dev'))
    elapsed = time.monotonic() - start
    memory = parse_memory(_read(PROC / 'meminfo'))
    thermal, thermal_truncated = read_thermal()
    return {'observed_at': datetime.now(timezone.utc).isoformat(),
        'sample_seconds': round(elapsed, 3),
        'cpu': {'utilization_percent': cpu_percent(first_cpu, second_cpu), 'source': '/proc/stat'},
        'memory': {'values': memory, 'source': '/proc/meminfo'},
        'gpu': gpu,
        'network': {'interfaces': network_rates(first_network, second_network, elapsed),
                    'truncated': first_network is not None and second_network is not None and len(first_network.keys() | second_network.keys()) > 32,
                    'source': '/proc/net/dev'},
        'thermal': {'sensors': thermal, 'truncated': thermal_truncated, 'source': '/sys/class/thermal'}}


def collect_windows() -> dict[str, Any]:
    from newsrs import windows_metrics
    executable = windows_metrics.nvidia_smi()
    gpus = read_gpus(executable) if executable is not None else None
    first_cpu = windows_metrics.cpu_times()
    first_network = windows_metrics.network()
    start = time.monotonic()
    time.sleep(SAMPLE_SECONDS)
    second_cpu = windows_metrics.cpu_times()
    second_network = windows_metrics.network()
    elapsed = time.monotonic() - start
    memory = windows_metrics.memory()
    return {'observed_at': datetime.now(timezone.utc).isoformat(), 'sample_seconds': round(elapsed, 3),
        'cpu': {'utilization_percent': cpu_percent(first_cpu, second_cpu), 'source': 'Windows GetSystemTimes (nad 64 procesorů jen skupina vlákna)'},
        'memory': {'values': memory, 'source': 'Windows GlobalMemoryStatusEx'},
        'gpu': {'devices': gpus, 'source': 'Windows nvidia-smi (systémová složka nebo Program Files)'},
        'network': {'interfaces': network_rates(first_network, second_network, elapsed),
                    'truncated': first_network is not None and second_network is not None and len(first_network.keys() | second_network.keys()) > 32,
                    'source': 'Windows GetIfTable2'},
        'thermal': {'sensors': None, 'truncated': False, 'source': 'Windows: nepodporováno'}}


class Collector:
    def __init__(self):
        self._lock = Lock(); self._cached = None; self._last = 0.0; self._wall_last = 0.0

    def get(self):
        with self._lock:
            wall_age = time.time() - self._wall_last
            if (self._cached is None or time.monotonic() - self._last >= CACHE_SECONDS
                    or not -2 <= wall_age < CACHE_SECONDS + 2
                    or _host_gpu_stale(self._cached) or _host_gpu_unavailable(self._cached)):
                self._cached = collect(); self._last = time.monotonic(); self._wall_last = time.time()
            return self._cached


def _host_gpu_stale(value):
    gpu = value.get('gpu', {})
    if 'observed_at' not in gpu:
        return False
    try:
        from newsrs.music_watch_gpu import MAX_AGE
        timestamp = datetime.fromisoformat(gpu['observed_at'])
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            return True
        age = (datetime.now(timezone.utc) - timestamp).total_seconds()
        return not -2 <= age <= MAX_AGE
    except (AttributeError, TypeError, ValueError, OverflowError):
        return True


def _host_gpu_unavailable(value):
    if 'observed_at' not in value.get('gpu', {}):
        return False
    if not Path('/.flatpak-info').is_file() or os.environ.get('NEWSRS_MUSIC_WORKER_MODE') != 'external':
        return True
    from newsrs.db import default_database_path
    from newsrs.music_watch_gpu import observe_gpu
    return observe_gpu(default_database_path().parent) is None


collector = Collector()


@router.get('/metrics')
def metrics(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return collector.get()
