"""Minimal shared-login history: no credentials, peer addresses or content."""
from contextlib import closing
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request

router = APIRouter(prefix='/api/v1/access-events', tags=['access'])
_ACTIONS = frozenset({'login_accepted','login_rejected','login_limited','login_error','logout'})
_REF = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
logger = logging.getLogger(__name__)


def record_access_event(path: Path, action: str, session_ref: str | None = None) -> bool:
    valid_ref = isinstance(session_ref, str) and _REF.fullmatch(session_ref) is not None
    if action not in _ACTIONS or (not valid_ref if action in ('login_accepted','logout') else session_ref is not None):
        return False
    try:
        stamp = datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
        uri = Path(path).resolve(strict=True).as_uri() + '?mode=rw'
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as database:
            database.execute('PRAGMA trusted_schema=OFF')
            database.execute('INSERT INTO access_events (created_at,action,session_ref) VALUES (?,?,?)',
                             (stamp, action, session_ref))
            database.commit()
        return True
    except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError):
        logger.warning('Access event could not be recorded')
        return False


@router.get('')
def list_access_events(response: Response, before: int | None = Query(default=None, ge=1, le=2**53-1),
                       limit: int = Query(default=30, ge=1, le=100),
                       session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    params = {'limit':limit + 1}
    where = ''
    if before is not None:
        where = 'WHERE id < :before'
        params['before'] = before
    rows = session.execute(text(f'SELECT id,created_at,action,session_ref FROM access_events {where} ORDER BY id DESC LIMIT :limit'), params).mappings().all()
    result = []
    for row in rows:
        try:
            stamp = datetime.fromisoformat(row['created_at'].replace('Z','+00:00'))
            if stamp.tzinfo is None or stamp.utcoffset() != timezone.utc.utcoffset(stamp): raise ValueError
            normalized = stamp.isoformat(timespec='microseconds').replace('+00:00','Z')
            if (normalized != row['created_at'] or row['action'] not in _ACTIONS or
                    type(row['id']) is not int or not 1 <= row['id'] <= 2**53-1):
                raise ValueError
            needs_ref = row['action'] in ('login_accepted','logout')
            valid_ref = isinstance(row['session_ref'],str) and _REF.fullmatch(row['session_ref']) is not None
            if (needs_ref and not valid_ref) or (not needs_ref and row['session_ref'] is not None):
                raise ValueError
        except (AttributeError, TypeError, ValueError, OverflowError):
            raise HTTPException(500, 'Historii přístupů nelze načíst.') from None
        result.append(dict(row))
    return {'events':result[:limit], 'next_before':result[limit-1]['id'] if len(result) > limit else None}
