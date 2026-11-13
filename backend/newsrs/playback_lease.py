"""Short, database-coordinated lease for cooperating local playlist players."""
from hashlib import sha256
from hmac import compare_digest
import re
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Literal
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


class LocalPlayerSample(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    player_id: str
    phase: Literal['playing','paused']
    entry_id: str
    transition: int = Field(ge=0, le=2147483647)
    position_seconds: float | None = Field(ge=0, le=604800, allow_inf_nan=False)
    duration_seconds: float | None = Field(gt=0, le=604800, allow_inf_nan=False)
    buffering: bool | None = None

    @field_validator('player_id','entry_id')
    @classmethod
    def valid_id(cls, value):
        if not _canonical(value): raise ValueError('Neplatný identifikátor přehrávače.')
        return value

    @model_validator(mode='after')
    def valid_position(self):
        if self.position_seconds is not None and self.duration_seconds is not None and self.position_seconds > self.duration_seconds + 1:
            raise ValueError('Neplatná pozice přehrávače.')
        if self.phase == 'paused' and self.buffering is True:
            raise ValueError('Pozastavený přehrávač nehlásí čekání na data.')
        return self


class PlaybackReport(LeaseRequest):
    entry_id: str | None = None
    play_id: str | None = None
    local_player: LocalPlayerSample | None = None

    @field_validator('entry_id', 'play_id')
    @classmethod
    def valid_entry(cls, value):
        if value is not None and not _canonical(value):
            raise ValueError('Neplatná položka playlistu.')
        return value

    @model_validator(mode='after')
    def play_requires_entry(self):
        if self.local_player and ((self.local_player.phase == 'playing' and self.entry_id != self.local_player.entry_id) or (self.local_player.phase == 'paused' and self.entry_id is not None)):
            raise ValueError('Hlášení přehrávače neodpovídá stavu přehrávání.')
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
    changed=session.execute(text('UPDATE idle_player_epoch SET revision=revision+1 WHERE id=1 AND revision<2147483647'))
    if changed.rowcount!=1:raise HTTPException(409,'Verzi přehrávače již nelze zvýšit.')
    token = secrets.token_urlsafe(32)
    session.execute(text('DELETE FROM playlist_playback_lease WHERE id=1'))
    session.execute(text('DELETE FROM local_player_report WHERE id=1'))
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
    local_entry = session.get(PlaylistEntry, data.local_player.entry_id) if data.local_player else None
    if data.local_player and not _playable(session, local_entry):
        session.execute(text('DELETE FROM local_player_report WHERE id=1'))
        session.commit()
        raise HTTPException(409, 'Skladba již není v playlistu nebo vyžaduje kontrolu.', headers={'Cache-Control':'no-store', 'X-NewsRS-Playback-Error':'not_playable'})
    if data.play_id:
        existing = session.get(PlaylistPlaybackEvent, data.play_id)
        if existing and (existing.entry_id != entry.id or existing.artifact_id != entry.artifact_id):
            raise HTTPException(409, 'Záznam přehrávání neodpovídá skladbě.', headers={'Cache-Control': 'no-store'})
        if existing is None:
            session.add(PlaylistPlaybackEvent(id=data.play_id, entry_id=entry.id, artifact_id=entry.artifact_id))
    session.execute(text('UPDATE playlist_playback_lease SET expires_unix=:expires, reported_entry_id=:entry, reported_at=:reported_at WHERE id=1'),
                    {'expires': now + TTL_SECONDS, 'entry': entry.id if entry else None, 'reported_at': now if entry else None})
    if data.local_player:
        sample=data.local_player
        session.execute(text('''INSERT INTO local_player_report(id,token_hash,player_id,phase,entry_id,transition,position_seconds,duration_seconds,reported_at,buffering)
            VALUES(1,:hash,:player,:phase,:entry,:transition,:position,:duration,:now,:buffering)
            ON CONFLICT(id) DO UPDATE SET token_hash=:hash,player_id=:player,phase=:phase,entry_id=:entry,transition=:transition,position_seconds=:position,duration_seconds=:duration,reported_at=:now,buffering=:buffering'''),
            {'hash':row['token_hash'],'player':sample.player_id,'phase':sample.phase,'entry':sample.entry_id,'transition':sample.transition,
             'position':sample.position_seconds,'duration':sample.duration_seconds,'now':now,'buffering':sample.buffering})
    else:
        session.execute(text('DELETE FROM local_player_report WHERE id=1'))
    from newsrs.agent_local_control import deliver
    command=deliver(session,data.local_player) if data.local_player else None
    session.commit()
    return {'valid_for_seconds': TTL_SECONDS, **({'command':command} if command else {})}


@router.post('/release')
def release(data: LeaseRequest, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    row = _lease(session)
    matched = _matches(row, data.token)
    if matched:
        session.execute(text('DELETE FROM local_player_report WHERE id=1'))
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


def local_status(response: Response, session: Session):
    """Recent state reported by the lease-holding browser, not an audio or delivery probe."""
    response.headers['Cache-Control']='private, no-store'
    session.execute(text('BEGIN'))
    return local_status_locked(session)


def local_status_locked(session):
    lease=_lease(session);now=time.time()
    sample=session.execute(text('SELECT * FROM local_player_report WHERE id=1')).mappings().one_or_none()
    if (not lease or not sample or lease['expires_unix']<=now or sample['token_hash']!=lease['token_hash']
            or not 0<=now-sample['reported_at']<=REPORT_VALID_SECONDS):return {'reported':None}
    buffering=sample['buffering']
    if buffering is not None and (type(buffering) is not int or buffering not in (0,1) or (sample['phase']=='paused' and buffering==1)):
        return {'reported':None}
    entry=session.get(PlaylistEntry,sample['entry_id'])
    if not _playable(session,entry):return {'reported':None}
    artifact,job=_track(session,entry.artifact_id);lyric=session.get(LyricRevision,job.lyric_revision_id);document=session.get(LyricDocument,lyric.document_id)
    return {'reported':{'player_id':sample['player_id'],'phase':sample['phase'],'entry_id':entry.id,
        'transition':sample['transition'],'position_seconds':sample['position_seconds'],'duration_seconds':sample['duration_seconds'], 'buffering':None if buffering is None else bool(buffering),
        'reported_at':sample['reported_at'],'title':lyric.title,'source_title':document.source_title}}
