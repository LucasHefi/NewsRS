"""Sample local bridge state in the backend without storing media or identifiers."""
from datetime import datetime, timedelta, timezone
import logging
from threading import Event, Thread

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.alert_history import timestamp
from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.feeds import session_for_request
from newsrs.obs_hls_runtime import manager

router = APIRouter(prefix='/api/v1/live-alert-history', tags=['alerts'])
logger = logging.getLogger(__name__)
POLL_SECONDS = 10
MAX_EVENTS = 2000
MAX_CLOCK_SKEW = timedelta(seconds=30)
STATES = {
    'audio': frozenset(('stopped','unknown','idle','starting','resetting','sending','waiting','waiting_invalid','busy','failed','skipped')),
    'effect': frozenset(('stopped','unknown','disabled','ready','resetting','active','clipped','fallback','failed')),
}


def classify_audio(value):
    if not isinstance(value, dict): return 'unknown'
    if value.get('state') == 'stopped': return 'stopped'
    if value.get('state') != 'ready': return 'unknown'
    phase, skipped = value.get('phase'), value.get('skipped')
    if not isinstance(phase, str) or phase not in STATES['audio'] - {'stopped','unknown','skipped'} or type(skipped) is not int or not 0 <= skipped <= 1000:
        return 'unknown'
    return 'skipped' if phase == 'sending' and skipped else phase


def classify_effect(value):
    if not isinstance(value, dict): return 'unknown'
    state = value.get('state')
    if state == 'stopped': return 'stopped'
    if not isinstance(state, str) or state not in STATES['effect'] - {'stopped','unknown','clipped'}: return 'unknown'
    clipped = value.get('clipped_samples')
    latency = value.get('latency_frames')
    if (type(clipped) is not int or not 0 <= clipped <= 2**63-1 or
            not (latency is None or type(latency) is int and 0 <= latency <= 480000)):
        return 'unknown'
    return 'clipped' if state == 'active' and clipped else state


def valid_row(row, *, event=False):
    if row['key'] not in STATES or row['state'] not in STATES[row['key']]: raise ValueError
    if timestamp(row['observed_at']) != row['observed_at']: raise ValueError
    if event and (type(row['id']) is not int or not 1 <= row['id'] <= 2**53-1): raise ValueError


def record_observation(session, states, observed_at):
    if set(states) != set(STATES) or any(value not in STATES[key] for key, value in states.items()):
        raise ValueError('Invalid live alert observation')
    stamp = timestamp(observed_at)
    observed = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    session.execute(text('BEGIN IMMEDIATE'))
    rows = session.execute(text('SELECT key,state,observed_at FROM live_alert_observation')).mappings().all()
    for row in rows: valid_row(dict(row))
    previous = {row['key']: row for row in rows}
    now = datetime.now(timezone.utc)
    newest = max((datetime.fromisoformat(row['observed_at'].replace('Z', '+00:00')) for row in rows), default=None)
    recovery = newest is not None and newest > now + MAX_CLOCK_SKEW and now - MAX_CLOCK_SKEW <= observed <= now + MAX_CLOCK_SKEW
    if observed > now + MAX_CLOCK_SKEW or (newest is not None and observed <= newest and not recovery):
        session.rollback(); return False
    for key, state in states.items():
        if key not in previous or previous[key]['state'] != state:
            session.execute(text('INSERT INTO live_alert_events(key,state,observed_at) VALUES (:key,:state,:stamp)'),
                            {'key':key,'state':state,'stamp':stamp})
        session.execute(text('''INSERT INTO live_alert_observation(key,state,observed_at) VALUES (:key,:state,:stamp)
            ON CONFLICT(key) DO UPDATE SET state=excluded.state,observed_at=excluded.observed_at'''),
            {'key':key,'state':state,'stamp':stamp})
    session.execute(text('DELETE FROM live_alert_events WHERE id NOT IN (SELECT id FROM live_alert_events ORDER BY id DESC LIMIT :limit)'), {'limit':MAX_EVENTS})
    session.commit(); return True


def observe_once():
    path = default_database_path()
    if not path.is_file(): return False
    started = datetime.now(timezone.utc).isoformat()
    try: audio = classify_audio(manager.check_live())
    except Exception: audio = 'unknown'
    try: effect = classify_effect(manager.control('effect'))
    except Exception: effect = 'unknown'
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            return record_observation(session, {'audio':audio, 'effect':effect}, started)
    finally: engine.dispose()


def start_live_alert_monitor():
    stop = Event()
    def run():
        while not stop.is_set():
            try: observe_once()
            except Exception: logger.warning('Sledování průběžného zvuku se nezdařilo; další pokus bude odložen.')
            stop.wait(POLL_SECONDS)
    thread = Thread(target=run, name='newsrs-live-alert-monitor', daemon=True)
    thread.start()
    return stop, thread


@router.get('')
def history(response: Response, before: int | None = Query(default=None,ge=1,le=2**53-1),
            limit: int = Query(default=30,ge=1,le=100), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN'))
    where = 'WHERE id < :before' if before is not None else ''
    events = session.execute(text(f'SELECT id,key,state,observed_at FROM live_alert_events {where} ORDER BY id DESC LIMIT :limit'),
                             {'before':before,'limit':limit+1}).mappings().all()
    latest = session.execute(text('SELECT key,state,observed_at FROM live_alert_observation')).mappings().all()
    try:
        for row in events: valid_row(dict(row), event=True)
        for row in latest: valid_row(dict(row))
        if len(latest) not in (0,2) or len({r['key'] for r in latest}) != len(latest) or len({r['observed_at'] for r in latest}) > 1:
            raise ValueError
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise HTTPException(500,'Historii průběžného zvuku nelze načíst.') from None
    return {'events':[dict(row) for row in events[:limit]],
            'last_observed_at':min((row['observed_at'] for row in latest), default=None),
            'next_before':events[limit-1]['id'] if len(events)>limit else None}
