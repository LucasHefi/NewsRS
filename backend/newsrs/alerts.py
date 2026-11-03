"""Read-only, bounded snapshot of explicitly monitored local conditions."""
from datetime import datetime, timedelta, timezone
import math
import shutil

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.system_metrics import collector as metrics_collector

router = APIRouter(prefix='/api/v1', tags=['alerts'])
GIB = 1024 ** 3
MIB = 1024 ** 2
GPU_WARNING_C = 85
GPU_CRITICAL_C = 95


def disk_available() -> int | None:
    try:
        available = shutil.disk_usage(default_database_path().parent).free
        return available if available >= 0 else None
    except (AttributeError, OSError, ValueError, OverflowError):
        return None


def gpu_conditions():
    """Summarize available NVIDIA temperature readings without device names."""
    try:
        snapshot = metrics_collector.get()
        devices = snapshot['gpu']['devices']
        observed_at = snapshot['gpu'].get('observed_at', snapshot['observed_at'])
        if not isinstance(observed_at, str) or not isinstance(devices, list) or not 1 <= len(devices) <= 32:
            return 'unknown', None, None
        timestamp = datetime.fromisoformat(observed_at.replace('Z', '+00:00'))
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            return 'unknown', None, None
        if 'observed_at' in snapshot['gpu']:
            from newsrs.music_watch_gpu import MAX_AGE
            age = (datetime.now(timezone.utc) - timestamp).total_seconds()
            if not -2 <= age <= MAX_AGE:
                return 'unknown', None, None
        temperatures = []
        for device in devices:
            if not isinstance(device, dict):
                return 'unknown', None, None
            value = device.get('temperature_celsius')
            if type(value) in (int, float) and math.isfinite(value) and -40 <= value <= 150:
                temperatures.append(value)
        if not temperatures:
            return 'unknown', observed_at, None
        state = 'available' if len(temperatures) == len(devices) else 'partial'
        hot = [value for value in temperatures if value >= GPU_WARNING_C]
        issue = ({'key': 'gpu_temperature', 'severity': 'critical' if max(hot) >= GPU_CRITICAL_C else 'warning',
                  'count': len(hot), 'highest_celsius': max(hot)} if hot else None)
        return state, observed_at, issue
    except Exception:
        # A failed optional sensor must not fabricate a healthy GPU or hide other alerts.
        return 'unknown', None, None


@router.get('/alerts')
def alerts(response: Response, session: Session = Depends(session_for_request)):
    now = datetime.now(timezone.utc)
    upper = now.isoformat(timespec='microseconds').replace('+00:00', 'Z')
    cutoff = (now - timedelta(hours=24)).isoformat(timespec='microseconds').replace('+00:00', 'Z')
    # Both counts describe the same database snapshot, without exposing names,
    # URLs, server messages, generation prompts or other user content.
    session.execute(text('BEGIN'))
    feeds = session.execute(text("""SELECT count(*) FROM feeds AS f WHERE f.enabled=1 AND
        (f.last_refresh_error IS NOT NULL OR f.last_refresh_conflicts > 0 OR EXISTS
         (SELECT 1 FROM feed_conflict_records c WHERE c.feed_id=f.id AND c.ignored_at IS NULL))""")).scalar_one()
    jobs = session.execute(text("SELECT count(*) FROM generation_jobs WHERE status IN ('failed','interrupted') AND updated_at >= :cutoff AND updated_at <= :upper"), {'cutoff': cutoff, 'upper': upper}).scalar_one()
    session.rollback()
    free = disk_available()
    gpu_state, gpu_observed_at, gpu_issue = gpu_conditions()
    issues = []
    if free is not None and free < GIB:
        issues.append({'key': 'disk', 'severity': 'critical' if free < 256 * MIB else 'warning', 'count': 1,
                       'available_bytes': free})
    if feeds:
        issues.append({'key': 'feeds', 'severity': 'warning', 'count': feeds})
    if jobs:
        issues.append({'key': 'jobs', 'severity': 'warning', 'count': jobs})
    if gpu_issue:
        issues.append(gpu_issue)
    response.headers['Cache-Control'] = 'no-store'
    return {'observed_at': now.isoformat(), 'issues': issues,
            'checks': {'feeds': 'available', 'jobs': 'available', 'disk': 'available' if free is not None else 'unknown',
                       'obs': 'not_monitored', 'gpu': gpu_state}, 'gpu_observed_at': gpu_observed_at}
