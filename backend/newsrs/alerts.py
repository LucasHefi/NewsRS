"""Read-only, bounded snapshot of explicitly monitored local conditions."""
from datetime import datetime, timedelta, timezone
import os

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request

router = APIRouter(prefix='/api/v1', tags=['alerts'])
GIB = 1024 ** 3
MIB = 1024 ** 2


def disk_available() -> int | None:
    try:
        info = os.statvfs(default_database_path().parent)
        available = info.f_bavail * info.f_frsize
        return available if available >= 0 else None
    except (AttributeError, OSError, ValueError, OverflowError):
        return None


@router.get('/alerts')
def alerts(response: Response, session: Session = Depends(session_for_request)):
    now = datetime.now(timezone.utc)
    upper = now.isoformat(timespec='microseconds').replace('+00:00', 'Z')
    cutoff = (now - timedelta(hours=24)).isoformat(timespec='microseconds').replace('+00:00', 'Z')
    # Both counts describe the same database snapshot, without exposing names,
    # URLs, server messages, generation prompts or other user content.
    session.execute(text('BEGIN'))
    feeds = session.execute(text("SELECT count(*) FROM feeds WHERE enabled=1 AND last_refresh_error IS NOT NULL")).scalar_one()
    jobs = session.execute(text("SELECT count(*) FROM generation_jobs WHERE status IN ('failed','interrupted') AND updated_at >= :cutoff AND updated_at <= :upper"), {'cutoff': cutoff, 'upper': upper}).scalar_one()
    session.rollback()
    free = disk_available()
    issues = []
    if free is not None and free < GIB:
        issues.append({'key': 'disk', 'severity': 'critical' if free < 256 * MIB else 'warning', 'count': 1,
                       'available_bytes': free})
    if feeds:
        issues.append({'key': 'feeds', 'severity': 'warning', 'count': feeds})
    if jobs:
        issues.append({'key': 'jobs', 'severity': 'warning', 'count': jobs})
    response.headers['Cache-Control'] = 'no-store'
    return {'observed_at': now.isoformat(), 'issues': issues,
            'checks': {'feeds': 'available', 'jobs': 'available', 'disk': 'available' if free is not None else 'unknown',
                       'obs': 'not_monitored', 'gpu': 'not_monitored'}}
