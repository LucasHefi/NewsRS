"""One-use, time-limited OBS video change prepared from a saved stream draft.

The agent API provisions OBS credentials separately. A preview is an in-memory
capability, valid only in this process. It never starts or stops any output.
"""
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest, digest
import os
import re
import secrets
import threading
import time

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator
from sqlalchemy.orm import Session

from newsrs import obs_video_apply, stream_profiles
from newsrs.obs_status import CheckInput

TTL = 60
MAX_PENDING = 64
_key = secrets.token_bytes(32)
_guard = threading.Lock()
_pending: dict[str, 'Preview'] = {}


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_revision: int = Field(ge=1, le=1_000_000)


class ApplyRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    ticket: str = Field(min_length=43, max_length=43, pattern=r'^[A-Za-z0-9_-]{43}$')
    confirmed: bool

    @field_validator('confirmed')
    @classmethod
    def explicit_confirmation(cls, value):
        if value is not True:
            raise ValueError('Potvrďte změnu obrazového nastavení.')
        return value


@dataclass(frozen=True)
class Preview:
    deadline: float
    profile_id: str
    revision: int
    credentials: bytes
    preview_grant: bytes
    target: dict
    obs_profile: str
    obs_video: dict


def _now():
    return time.monotonic()


def _config():
    raw_port = os.environ.get('NEWSRS_AGENT_OBS_VIDEO_PORT', '')
    password = os.environ.get('NEWSRS_AGENT_OBS_VIDEO_PASSWORD', '')
    if not raw_port.isascii() or not raw_port.isdecimal() or len(raw_port) > 5 or not 1 <= int(raw_port) <= 65535:
        raise HTTPException(503, 'Místní připojení OBS není správně nastavené.')
    try:
        connection = CheckInput(port=int(raw_port), password=SecretStr(password))
        fingerprint = digest(_key, (str(connection.port) + '\0' + password).encode('utf-8'), 'sha256')
    except (ValidationError, UnicodeError):
        raise HTTPException(503, 'Místní připojení OBS není správně nastavené.') from None
    return connection, fingerprint


def _profile(session: Session, profile_id: str, expected: int):
    current = stream_profiles._current(session, profile_id)
    if current['revision'] != expected:
        raise HTTPException(409, 'Profil se změnil; načtěte aktuální verzi.')
    try:
        target = obs_video_apply.Target.model_validate({key: current['draft'][key] for key in
            ('width', 'height', 'fps_numerator', 'fps_denominator')})
    except (KeyError, ValidationError):
        raise HTTPException(422, 'Obrazové nastavení návrhu nelze přenést do OBS.') from None
    return target.model_dump()


def _hash(ticket: str) -> str:
    return sha256(ticket.encode('ascii')).hexdigest()


def _preview_grant():
    value = os.environ.get('NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN', '')
    if re.fullmatch(r'[A-Za-z0-9_-]{43}', value, flags=re.ASCII) is None:
        raise HTTPException(409, 'Oprávnění k náhledu se změnilo; vytvořte nový náhled.')
    return digest(_key, b'preview-grant\0' + value.encode('ascii'), 'sha256')


def _put(item: Preview):
    with _guard:
        now = _now()
        for key in [key for key, value in _pending.items() if value.deadline <= now]:
            del _pending[key]
        if len(_pending) >= MAX_PENDING:
            raise HTTPException(503, 'Příliš mnoho čekajících náhledů; zkuste to později.')
        ticket = secrets.token_urlsafe(32)
        _pending[_hash(ticket)] = item
        return ticket


def _take(ticket: str):
    with _guard:
        result = _pending.pop(_hash(ticket), None)
    if result is None or result.deadline <= _now():
        raise HTTPException(409, 'Náhled vypršel nebo již byl použit; vytvořte nový.')
    return result


async def preview(profile_id: str, data: PreviewRequest, request: Request, response: Response, session: Session):
    target = _profile(session, profile_id, data.expected_revision)
    connection, credentials = _config()
    grant = _preview_grant()
    presented = request.headers.get('authorization', '').partition(' ')[2]
    try:
        presented_grant = digest(_key, b'preview-grant\0' + presented.encode('ascii'), 'sha256')
    except UnicodeError:
        raise HTTPException(409, 'Oprávnění k náhledu se změnilo; vytvořte nový náhled.') from None
    if not compare_digest(grant, presented_grant):
        raise HTTPException(409, 'Oprávnění k náhledu se změnilo; vytvořte nový náhled.')
    state = await obs_video_apply._run(connection, request, response, False)
    # A concurrent profile edit while communicating with OBS invalidates this preview.
    if _profile(session, profile_id, data.expected_revision) != target:
        raise HTTPException(409, 'Profil se změnil; načtěte aktuální verzi.')
    if not compare_digest(grant, _preview_grant()):
        raise HTTPException(409, 'Oprávnění k náhledu se změnilo; vytvořte nový náhled.')
    allowed = state['supported'] and not state['stream_active'] and not state['recording_active']
    ticket = None
    if allowed:
        ticket = _put(Preview(deadline=_now() + TTL, profile_id=profile_id, revision=data.expected_revision,
                              credentials=credentials, preview_grant=grant, target=target,
                              obs_profile=state['profile'], obs_video=state['video']))
    return {'profile_id': profile_id, 'revision': data.expected_revision, 'target': target, 'obs': state,
            'ticket': ticket, 'valid_for_seconds': TTL if ticket else 0}


async def apply(data: ApplyRequest, request: Request, response: Response, session: Session):
    item = _take(data.ticket)  # one attempt, including failure and uncertain result
    connection, credentials = _config()
    if not compare_digest(item.credentials, credentials):
        raise HTTPException(409, 'Připojení OBS se změnilo; vytvořte nový náhled.')
    if not compare_digest(item.preview_grant, _preview_grant()):
        raise HTTPException(409, 'Oprávnění k náhledu se změnilo; vytvořte nový náhled.')
    target = _profile(session, item.profile_id, item.revision)
    if target != item.target:
        raise HTTPException(409, 'Profil se změnil; vytvořte nový náhled.')
    change = obs_video_apply.ApplyInput(port=connection.port, password=connection.password,
        target=obs_video_apply.Target.model_validate(item.target), expected=obs_video_apply.VideoState.model_validate(item.obs_video),
        expected_profile=item.obs_profile, confirmed=True)
    result = await obs_video_apply._run(change, request, response, True)
    return {'profile_id': item.profile_id, 'revision': item.revision, 'result': result}
