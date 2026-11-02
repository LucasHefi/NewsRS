"""Short, database-coordinated lease for cooperating local playlist players."""
from hashlib import sha256
from hmac import compare_digest
import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request

router = APIRouter(prefix='/api/v1/playback/lease', tags=['playback'])
TTL_SECONDS = 20
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)


class LeaseRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    token: str = Field(min_length=43, max_length=43)


def _lease(session):
    return session.execute(text('SELECT token_hash, expires_unix FROM playlist_playback_lease WHERE id=1')).mappings().first()


def _digest(value: str) -> str:
    return sha256(value.encode('ascii')).hexdigest()


def _matches(row, value: str) -> bool:
    return bool(row and TOKEN.fullmatch(value) and compare_digest(row['token_hash'], _digest(value)))


@router.post('/acquire')
def acquire(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    row = _lease(session); now = time.time()
    if row and row['expires_unix'] > now:
        raise HTTPException(409, 'Playlist se již přehrává v jiném okně aplikace.', headers={'Cache-Control': 'no-store'})
    token = secrets.token_urlsafe(32)
    session.execute(text('DELETE FROM playlist_playback_lease WHERE id=1'))
    session.execute(text('INSERT INTO playlist_playback_lease (id,token_hash,expires_unix) VALUES (1,:hash,:expires)'),
                    {'hash': _digest(token), 'expires': now + TTL_SECONDS})
    session.commit()
    return {'token': token, 'valid_for_seconds': TTL_SECONDS}


@router.post('/heartbeat')
def heartbeat(data: LeaseRequest, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    row = _lease(session); now = time.time()
    if not _matches(row, data.token) or row['expires_unix'] <= now:
        raise HTTPException(409, 'Oprávnění k přehrávání vypršelo.', headers={'Cache-Control': 'no-store'})
    session.execute(text('UPDATE playlist_playback_lease SET expires_unix=:expires WHERE id=1'), {'expires': now + TTL_SECONDS})
    session.commit()
    return {'valid_for_seconds': TTL_SECONDS}


@router.post('/release')
def release(data: LeaseRequest, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    row = _lease(session)
    matched = _matches(row, data.token)
    if matched:
        session.execute(text('DELETE FROM playlist_playback_lease WHERE id=1'))
    session.commit()
    return {'released': matched}
