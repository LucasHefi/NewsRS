"""Short, database-coordinated lease for cooperating local playlist players."""
from hashlib import sha256
from hmac import compare_digest
import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import LyricDocument, LyricRevision, PlaylistEntry, PlaylistPlaybackEvent
from newsrs.playlist import _file_present, _valid_source
from newsrs.tracks import _canonical, _latest_decision, _track

router = APIRouter(prefix='/api/v1/playback/lease', tags=['playback'])
TTL_SECONDS = 20
REPORT_VALID_SECONDS = 9
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)


class LeaseRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    token: str = Field(min_length=43, max_length=43)


class PlaybackReport(LeaseRequest):
    entry_id: str | None = None
    play_id: str | None = None

    @field_validator('entry_id', 'play_id')
    @classmethod
    def valid_entry(cls, value):
        if value is not None and not _canonical(value):
            raise ValueError('Neplatná položka playlistu.')
        return value

    @model_validator(mode='after')
    def play_requires_entry(self):
        if self.play_id and not self.entry_id:
            raise ValueError('Záznam přehrávání vyžaduje položku playlistu.')
        return self


def _lease(session):
    return session.execute(text('SELECT token_hash, expires_unix, reported_entry_id, reported_at FROM playlist_playback_lease WHERE id=1')).mappings().first()


def _digest(value: str) -> str:
    return sha256(value.encode('ascii')).hexdigest()


def _matches(row, value: str) -> bool:
    return bool(row and TOKEN.fullmatch(value) and compare_digest(row['token_hash'], _digest(value)))


def _playable(session, entry) -> bool:
    if entry is None:
        return False
    artifact, job = _track(session, entry.artifact_id)
    decision = _latest_decision(session, artifact.id)
    return bool(decision and decision.decision == 'approved' and all(_valid_source(session, job)) and _file_present(artifact))


@router.post('/acquire')
def acquire(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    row = _lease(session); now = time.time()
    if row and row['expires_unix'] > now:
        raise HTTPException(409, 'Playlist už používá jiný přehrávač NewsRS nebo průběžný zvukový tok.', headers={'Cache-Control': 'no-store'})
    token = secrets.token_urlsafe(32)
    session.execute(text('DELETE FROM playlist_playback_lease WHERE id=1'))
    session.execute(text('INSERT INTO playlist_playback_lease (id,token_hash,expires_unix) VALUES (1,:hash,:expires)'),
                    {'hash': _digest(token), 'expires': now + TTL_SECONDS})
    session.commit()
    return {'token': token, 'valid_for_seconds': TTL_SECONDS}


@router.post('/heartbeat')
def heartbeat(data: PlaybackReport, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    row = _lease(session); now = time.time()
    if not _matches(row, data.token) or row['expires_unix'] <= now:
        raise HTTPException(409, 'Oprávnění k přehrávání vypršelo.', headers={'Cache-Control': 'no-store'})
    entry = session.get(PlaylistEntry, data.entry_id) if data.entry_id else None
    if data.entry_id and not _playable(session, entry):
        session.execute(text('UPDATE playlist_playback_lease SET expires_unix=:expires, reported_entry_id=NULL, reported_at=NULL WHERE id=1'),
                        {'expires': now + TTL_SECONDS})
        session.commit()
        raise HTTPException(409, 'Skladba již není v playlistu nebo vyžaduje kontrolu.',
                            headers={'Cache-Control': 'no-store', 'X-NewsRS-Playback-Error': 'not_playable'})
    if data.play_id:
        existing = session.get(PlaylistPlaybackEvent, data.play_id)
        if existing and (existing.entry_id != entry.id or existing.artifact_id != entry.artifact_id):
            raise HTTPException(409, 'Záznam přehrávání neodpovídá skladbě.', headers={'Cache-Control': 'no-store'})
        if existing is None:
            session.add(PlaylistPlaybackEvent(id=data.play_id, entry_id=entry.id, artifact_id=entry.artifact_id))
    session.execute(text('UPDATE playlist_playback_lease SET expires_unix=:expires, reported_entry_id=:entry, reported_at=:reported_at WHERE id=1'),
                    {'expires': now + TTL_SECONDS, 'entry': entry.id if entry else None, 'reported_at': now if entry else None})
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


@router.get('/current')
def current_report(response: Response, session: Session = Depends(session_for_request)):
    """A recent player report, not independent proof that audio is audible."""
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN'))
    row = _lease(session); now = time.time()
    if (not row or not row['reported_entry_id'] or row['reported_at'] is None or row['expires_unix'] <= now
            or not 0 <= now - row['reported_at'] <= REPORT_VALID_SECONDS):
        return {'reported': None}
    entry = session.get(PlaylistEntry, row['reported_entry_id'])
    if not _playable(session, entry):
        return {'reported': None}
    artifact, job = _track(session, entry.artifact_id)
    lyric = session.get(LyricRevision, job.lyric_revision_id)
    document = session.get(LyricDocument, lyric.document_id)
    return {'reported': {'entry_id': entry.id, 'title': lyric.title,
                         'source_title': document.source_title, 'reported_at': row['reported_at']}}
