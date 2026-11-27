"""Bounded, process-local computer observations independent of OBS.

The history is intentionally volatile: no user database or backup is changed.
"""
from collections import deque
from datetime import datetime, timedelta, timezone
import math
from threading import Event, Lock, Thread

from fastapi import APIRouter, Response

from newsrs.system_metrics import collector, _host_gpu_stale

INTERVAL_SECONDS = 10
RETENTION_SECONDS = 24 * 60 * 60
MAX_SAMPLES = RETENTION_SECONDS // INTERVAL_SECONDS + 1
router = APIRouter(prefix='/api/v1/system', tags=['system-history'])


def _percent(value):
    return float(value) if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 100 else None


class History:
    def __init__(self):
        self._lock = Lock()
        self._samples = deque(maxlen=MAX_SAMPLES)

    def add(self, data, now=None):
        now = now or datetime.now(timezone.utc)
        observed = datetime.fromisoformat(data['observed_at'].replace('Z', '+00:00'))
        if observed.tzinfo is None or abs((now - observed).total_seconds()) > 15:
            raise ValueError('Stale measurement')
        memory = data.get('memory', {}).get('values') or {}
        total, used = memory.get('total_bytes'), memory.get('used_estimate_bytes')
        ram = _percent(100 * used / total) if type(total) in (int, float) and type(used) in (int, float) and total > 0 else None
        devices = data.get('gpu', {}).get('devices') or []
        gpu = _percent(devices[0].get('utilization_percent')) if devices and not _host_gpu_stale(data) else None
        sample = {'observed_at': observed.isoformat(), 'cpu': _percent(data.get('cpu', {}).get('utilization_percent')), 'ram': ram, 'gpu': gpu}
        with self._lock:
            # A clock adjustment must not turn an older observation into a new one.
            if self._samples and observed <= datetime.fromisoformat(self._samples[-1]['observed_at']):
                return
            self._samples.append(sample)
            self._prune(now)

    def _prune(self, now):
        cutoff = now - timedelta(seconds=RETENTION_SECONDS)
        while self._samples and datetime.fromisoformat(self._samples[0]['observed_at']) < cutoff:
            self._samples.popleft()

    def read(self, now=None):
        now = now or datetime.now(timezone.utc)
        with self._lock:
            self._prune(now)
            return [dict(sample) for sample in self._samples]


history = History()


def start_history():
    stop = Event()
    def run():
        while not stop.is_set():
            try:
                history.add(collector.get())
            except Exception:
                # A missed observation is a gap, not a fabricated zero.
                pass
            stop.wait(INTERVAL_SECONDS)
    thread = Thread(target=run, name='newsrs-system-history', daemon=True)
    thread.start()
    return stop, thread


@router.get('/history')
def system_history(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return {'interval_seconds': INTERVAL_SECONDS, 'retention_seconds': RETENTION_SECONDS,
            'volatile': True, 'samples': history.read()}
