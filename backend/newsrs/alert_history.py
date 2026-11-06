"""Background observation of alert transitions without collecting user content."""
from datetime import datetime, timedelta, timezone
import logging
from threading import Event, Thread

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import alerts
from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.feeds import session_for_request

router = APIRouter(prefix='/api/v1/alert-history', tags=['alerts'])
logger = logging.getLogger(__name__)
KEYS = ('disk', 'feeds', 'jobs', 'gpu_temperature')
STATES = ('normal', 'warning', 'critical', 'unknown')
COVERAGE = ('available', 'partial', 'unknown')
MAX_EVENTS = 2000
POLL_SECONDS = 30
MAX_CLOCK_SKEW = timedelta(seconds=30)


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError('UTC timestamp required')
    return parsed.isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _states(snapshot):
    issues = {issue['key']: issue for issue in snapshot['issues']}
    result = {}
    for key in KEYS:
        coverage = snapshot['checks']['gpu' if key == 'gpu_temperature' else key]
        issue = issues.get(key)
        state = issue['severity'] if issue else ('normal' if coverage == 'available' else 'unknown')
        if state not in STATES or coverage not in COVERAGE:
            raise ValueError('Invalid observation')
        result[key] = (state, coverage)
    return result


def record_observation(session: Session, snapshot):
    """Reject stale samples, while recovering from a large backward clock jump."""
    states = _states(snapshot)
    stamp = timestamp(snapshot['observed_at'])
    sample_time = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    session.execute(text('BEGIN IMMEDIATE'))
    previous = {row.key: row for row in session.execute(text(
        'SELECT key,state,coverage,observed_at FROM alert_observation_state')).all()}
    now = datetime.now(timezone.utc)
    newest = max((datetime.fromisoformat(timestamp(row.observed_at).replace('Z', '+00:00'))
                  for row in previous.values()), default=None)
    if sample_time > now + MAX_CLOCK_SKEW:
        session.rollback()
        return False
    rollback_recovery = (newest is not None and newest > now + MAX_CLOCK_SKEW
                         and now - MAX_CLOCK_SKEW <= sample_time <= now + MAX_CLOCK_SKEW)
    if newest is not None and newest >= sample_time and not rollback_recovery:
        session.rollback()
        return False
    for key, (state, coverage) in states.items():
        old = previous.get(key)
        if old is None or (old.state, old.coverage) != (state, coverage):
            session.execute(text('INSERT INTO alert_events (key,state,coverage,observed_at) VALUES (:key,:state,:coverage,:stamp)'),
                            {'key':key, 'state':state, 'coverage':coverage, 'stamp':stamp})
        session.execute(text('''INSERT INTO alert_observation_state (key,state,coverage,observed_at)
            VALUES (:key,:state,:coverage,:stamp) ON CONFLICT(key) DO UPDATE SET
            state=excluded.state,coverage=excluded.coverage,observed_at=excluded.observed_at'''),
            {'key':key, 'state':state, 'coverage':coverage, 'stamp':stamp})
    session.execute(text('DELETE FROM alert_events WHERE id NOT IN (SELECT id FROM alert_events ORDER BY id DESC LIMIT :limit)'), {'limit': MAX_EVENTS})
    session.commit()
    return True


def observe_once():
    path = default_database_path()
    if not path.is_file():
        return False
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            snapshot = alerts.alerts(Response(), session)
            return record_observation(session, snapshot)
    finally:
        engine.dispose()


def start_alert_monitor():
    stop = Event()
    def run():
        while not stop.is_set():
            try:
                observe_once()
            except Exception:
                # Exception text can contain database paths and must not be persisted.
                logger.warning('Sledování upozornění se nezdařilo; další pokus bude odložen.')
            stop.wait(POLL_SECONDS)
    thread = Thread(target=run, name='newsrs-alert-monitor', daemon=True)
    thread.start()
    return stop, thread


def _valid_row(row):
    if row['key'] not in KEYS or row['state'] not in STATES or row['coverage'] not in COVERAGE:
        raise ValueError
    if ((row['coverage'] == 'unknown' and row['state'] != 'unknown') or
        (row['coverage'] == 'available' and row['state'] == 'unknown') or
        (row['coverage'] == 'partial' and (row['key'] != 'gpu_temperature' or row['state'] == 'normal'))):
        raise ValueError
    if timestamp(row['observed_at']) != row['observed_at']:
        raise ValueError
    if 'id' in row and (type(row['id']) is not int or not 1 <= row['id'] <= 2**53-1):
        raise ValueError


@router.get('')
def history(response: Response, before: int | None = Query(default=None, ge=1, le=2**53-1),
            limit: int = Query(default=30, ge=1, le=100), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN'))
    where = 'WHERE id < :before' if before is not None else ''
    rows = session.execute(text(f'SELECT id,key,state,coverage,observed_at FROM alert_events {where} ORDER BY id DESC LIMIT :limit'),
                           {'before':before, 'limit':limit+1}).mappings().all()
    latest = session.execute(text('SELECT key,state,coverage,observed_at FROM alert_observation_state')).mappings().all()
    try:
        for row in [*rows, *latest]:
            _valid_row(row)
        if (len(latest) not in (0, len(KEYS)) or len({r['key'] for r in latest}) != len(latest)
                or len({r['observed_at'] for r in latest}) > 1):
            raise ValueError
    except (AttributeError, TypeError, ValueError, OverflowError):
        raise HTTPException(500, 'Historii upozornění nelze načíst.') from None
    return {'events':[dict(row) for row in rows[:limit]],
            'last_observed_at':min((row['observed_at'] for row in latest), default=None),
            'next_before':rows[limit-1]['id'] if len(rows) > limit else None}
