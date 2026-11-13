"""Optional background observation through the configured read-only OBS broker.

Only coarse states and UTC timestamps are persisted. No OBS credentials,
address, scene names, stream destination, or response text are stored.
"""
import asyncio
from datetime import datetime, timezone
import logging
import os
import time
from threading import Event, Thread

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.alert_history import MAX_CLOCK_SKEW, timestamp
from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.feeds import session_for_request
from newsrs.obs_status import get_broker_snapshot

router = APIRouter(prefix='/api/v1/obs-alert-history', tags=['alerts'])
logger = logging.getLogger(__name__)
STATES = ('disabled', 'starting', 'active', 'inactive', 'inactive_after_active', 'reconnecting', 'unavailable')
MAX_EVENTS = 2000
POLL_SECONDS = 10


def now():
    return datetime.now(timezone.utc)


def _stamp(value):
    return timestamp(value.isoformat())


class SettingsInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool
    expected_revision: int = Field(ge=0, lt=2147483647)


def _row(session):
    return session.execute(text('SELECT enabled,revision,state,last_attempt_at,last_success_at FROM obs_alert_monitor WHERE id=1')).mappings().one_or_none()


def _event(session, state, stamp):
    session.execute(text('INSERT INTO obs_alert_events(state,observed_at) VALUES (:state,:stamp)'), {'state':state,'stamp':stamp})
    session.execute(text('DELETE FROM obs_alert_events WHERE id NOT IN (SELECT id FROM obs_alert_events ORDER BY id DESC LIMIT :limit)'), {'limit':MAX_EVENTS})


def _record(session, revision, state, stamp, success):
    """Fence stale requests and recover after a large backward clock change."""
    session.execute(text('BEGIN IMMEDIATE'))
    old = _row(session)
    current = now()
    observed = datetime.fromisoformat(timestamp(stamp).replace('Z', '+00:00'))
    previous = (datetime.fromisoformat(timestamp(old['last_attempt_at']).replace('Z', '+00:00'))
                if old and old['last_attempt_at'] is not None else None)
    recovery = (previous is not None and previous > current + MAX_CLOCK_SKEW
                and current - MAX_CLOCK_SKEW <= observed <= current + MAX_CLOCK_SKEW)
    if (old is None or not old['enabled'] or old['revision'] != revision
            or observed > current + MAX_CLOCK_SKEW
            or (previous is not None and previous >= observed and not recovery)):
        session.rollback(); return False
    if old['state'] != state:
        _event(session, state, stamp)
    session.execute(text('''UPDATE obs_alert_monitor SET state=:state,last_attempt_at=:stamp,
        last_success_at=CASE WHEN :success THEN :stamp WHEN :recovery THEN NULL ELSE last_success_at END WHERE id=1'''),
        {'state':state,'stamp':stamp,'success':success,'recovery':recovery})
    session.commit(); return True


class Observer:
    def __init__(self):
        self.revision = None
        self.seen_active = False
        self.last_broker_check = None
        self.last_poll_wall = None
        self.next_prune = 0.0
        from newsrs.obs_metrics import Sampler
        self.sampler = Sampler()

    def observe(self):
        path = default_database_path()
        if not path.is_file(): return False
        engine = create_sqlite_engine(path)
        try:
            tick = time.monotonic()
            if tick >= self.next_prune:
                from newsrs.obs_metrics import prune
                with Session(engine) as session:
                    prune(session, now())
                self.next_prune = tick + 3600
            with Session(engine) as session:
                row = _row(session)
                revision = row['revision'] if row and row['enabled'] else None
            if revision != self.revision:
                self.revision = revision; self.seen_active = False
                self.last_broker_check = None
                self.last_poll_wall = None
                from newsrs.obs_metrics import Sampler
                self.sampler = Sampler()
            if revision is None: return False
            started = now()
            clock_rolled_back = self.last_poll_wall is not None and started < self.last_poll_wall
            self.last_poll_wall = started
            if clock_rolled_back:
                self.last_broker_check = None
                from newsrs.obs_metrics import Sampler
                self.sampler = Sampler()
            success = False; active = False; snapshot = None
            try:
                snapshot = asyncio.run(get_broker_snapshot())
                checked = datetime.fromisoformat(snapshot['checked_at'].replace('Z', '+00:00'))
                delta = (now() - checked).total_seconds()
                if checked.utcoffset() is None or not -5 <= delta <= 30 or type(snapshot['active']) is not bool or type(snapshot['reconnecting']) is not bool:
                    raise ValueError('Stale or invalid observation')
                if self.last_broker_check is not None and checked <= self.last_broker_check:
                    raise ValueError('Repeated or backwards observation')
                self.last_broker_check = checked
                active = snapshot['active']
                state = ('reconnecting' if snapshot['reconnecting'] else 'active' if active else
                         'inactive_after_active' if self.seen_active else 'inactive')
                success = True
            except Exception:
                # Broker errors and data are untrusted and may contain secrets.
                state = 'unavailable'
            with Session(engine) as session:
                recorded = _record(session, revision, state, _stamp(started), success)
            if recorded:
                # Metrics are best effort and never alter the alert observation.
                try:
                    from newsrs.obs_metrics import record
                    from newsrs.system_metrics import collector
                    try:
                        system = collector.get()
                    except Exception:
                        system = None
                    current = now()
                    sample = self.sampler.sample(snapshot if success else None, system, current, time.monotonic())
                    with Session(engine) as session:
                        if not record(session, revision, sample, current):
                            from newsrs.obs_metrics import Sampler
                            self.sampler = Sampler()
                except Exception:
                    from newsrs.obs_metrics import Sampler
                    self.sampler = Sampler()
                    logger.warning('Metriky OBS se nepodařilo uložit; kontinuita je přerušena.')
            if recorded and success and active:
                self.seen_active = True
            return recorded
        finally:
            engine.dispose()


def start_obs_alert_monitor():
    stop = Event(); observer = Observer()
    def run():
        while not stop.is_set():
            try:
                observer.observe()
            except Exception:
                logger.warning('Sledování OBS se nezdařilo; další pokus bude odložen.')
            stop.wait(POLL_SECONDS)
    thread = Thread(target=run, name='newsrs-obs-alert-monitor', daemon=True)
    thread.start()
    return stop, thread


def valid_row(row, *, event=False):
    if row['state'] not in STATES:
        raise ValueError
    if event:
        if type(row['id']) is not int or not 1 <= row['id'] <= 2**53-1:
            raise ValueError
        if timestamp(row['observed_at']) != row['observed_at']:
            raise ValueError
    else:
        if type(row['enabled']) is not int or row['enabled'] not in (0,1) or type(row['revision']) is not int or not 1 <= row['revision'] <= 2147483647:
            raise ValueError
        if (row['state']=='disabled') != (row['enabled']==0):
            raise ValueError
        for name in ('last_attempt_at','last_success_at'):
            if row[name] is not None and timestamp(row[name]) != row[name]:
                raise ValueError
        if row['last_success_at'] and (not row['last_attempt_at'] or row['last_success_at'] > row['last_attempt_at']):
            raise ValueError


@router.get('')
def history(response: Response, before: int | None = Query(default=None,ge=1,le=2**53-1),
            limit: int = Query(default=30,ge=1,le=100), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN'))
    row = _row(session)
    where = 'WHERE id < :before' if before is not None else ''
    events = session.execute(text(f'SELECT id,state,observed_at FROM obs_alert_events {where} ORDER BY id DESC LIMIT :limit'),
                             {'before':before,'limit':limit+1}).mappings().all()
    try:
        if row: valid_row(dict(row))
        for item in events: valid_row(dict(item),event=True)
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise HTTPException(500,'Historii sledování OBS nelze načíst.') from None
    return {'enabled':bool(row['enabled']) if row else False, 'revision':row['revision'] if row else 0,
            'state':row['state'] if row else 'disabled', 'last_attempt_at':row['last_attempt_at'] if row else None,
            'last_success_at':row['last_success_at'] if row else None,
            'broker_configured':bool(os.environ.get('NEWSRS_OBS_BROKER_SOCKET')),
            'events':[dict(event) for event in events[:limit]],
            'next_before':events[limit-1]['id'] if len(events)>limit else None}


@router.put('/settings')
def settings(data: SettingsInput, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    result = _settings_locked(data, session)
    session.commit()
    return result


def _settings_locked(data: SettingsInput, session: Session):
    """Change monitoring inside the caller's transaction."""
    row = _row(session); revision = row['revision'] if row else 0
    if revision != data.expected_revision:
        raise HTTPException(409,'Nastavení sledování OBS se změnilo. Obnovte stav.')
    enabled = bool(row['enabled']) if row else False
    if enabled == data.enabled:
        return {'enabled':enabled,'revision':revision,'changed':False}
    state = 'starting' if data.enabled else 'disabled'; stamp = _stamp(now())
    session.execute(text('''INSERT INTO obs_alert_monitor(id,enabled,revision,state,last_attempt_at,last_success_at)
        VALUES(1,:enabled,:revision,:state,NULL,NULL) ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,
        revision=excluded.revision,state=excluded.state,last_attempt_at=NULL,last_success_at=NULL'''),
        {'enabled':int(data.enabled),'revision':revision+1,'state':state})
    _event(session,state,stamp)
    return {'enabled':data.enabled,'revision':revision+1,'changed':True}
