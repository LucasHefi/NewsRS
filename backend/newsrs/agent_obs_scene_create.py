"""Internal preparation for reviewed creation of a NewsRS scene in OBS.

This module is not an API: callers must supply durable, one-shot authorization
and must never accept a Prepared instance from a client.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from hmac import compare_digest, digest
import os
import secrets
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_scene_control, obs_scene
from newsrs.agent_obs_vst import Observed, require_fresh
from newsrs.agent_obs_vst_control import _dataset
from newsrs.music_styles import canonical_id
from newsrs.visual_media import _scene

_key = secrets.token_bytes(32)


class Capabilities(Observed):
    browser_source: bool
    vlc_source: bool
    ffmpeg_source: bool


async def capabilities():
    connection, fingerprint = agent_scene_control._config()
    result = await obs_scene.scene_capabilities(connection)
    _, current = agent_scene_control._config()
    if not compare_digest(fingerprint, current):
        raise HTTPException(409, 'Připojení OBS se během načítání změnilo.')
    return require_fresh(Capabilities(observed_at=datetime.now(timezone.utc).isoformat(), **result))


class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    request_id: str
    visual_scene_id: str
    expected_scene_revision: int = Field(ge=1, le=2147483647)
    show_current: bool = False
    include_playlist_audio: bool = False
    audio_kind: Literal['vlc', 'hls', 'live'] = 'vlc'
    expected_playlist_revision: int | None = Field(default=None, ge=0, le=2147483647)
    _ids = field_validator('request_id', 'visual_scene_id')(canonical_id)

    @model_validator(mode='after')
    def validate_audio(self):
        if self.include_playlist_audio != (self.expected_playlist_revision is not None):
            raise ValueError('Je nutné uvést verzi playlistu právě pro zvukovou scénu.')
        if not self.include_playlist_audio and self.audio_kind != 'vlc':
            raise ValueError('Bez zvukové scény nelze vybrat zvukový most.')
        return self


@dataclass(frozen=True)
class Prepared:
    proposal: Proposal
    scene_name: str
    playlist: dict | None
    observation: obs_scene.SceneObservation
    dataset: str
    configuration: bytes
    page_port: int
    audio_port: int | None


def _port(name: str, *, required: bool) -> int | None:
    value = os.environ.get(name, '')
    if not value and not required:
        return None
    if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 65535:
        raise HTTPException(503, 'Port pro vytvoření OBS scény není nastavený.')
    return int(value)


def _configuration(proposal: Proposal):
    connection, _ = agent_scene_control._config()
    page_port = _port('NEWSRS_AGENT_OBS_SCENE_PAGE_PORT', required=True)
    audio_port = _port('NEWSRS_AGENT_OBS_SCENE_AUDIO_PORT', required=proposal.include_playlist_audio and proposal.audio_kind in ('hls', 'live')) if proposal.include_playlist_audio else None
    raw = f'{connection.port}\0{connection.password.get_secret_value()}\0{page_port}\0{audio_port}'
    return connection, page_port, audio_port, digest(_key, raw.encode('utf-8'), 'sha256')


def _input(proposal, connection, page_port, audio_port):
    return obs_scene.SceneInput(port=connection.port, password=connection.password,
        visual_scene_id=proposal.visual_scene_id, operation_id=proposal.request_id,
        page_port=page_port, show_current=proposal.show_current,
        include_playlist_audio=proposal.include_playlist_audio, audio_kind=proposal.audio_kind, audio_port=audio_port)


def _local_snapshot(proposal: Proposal, session: Session):
    scene = _scene(session, proposal.visual_scene_id)
    if scene['revision'] != proposal.expected_scene_revision:
        raise HTTPException(409, 'Scéna se změnila; načtěte ji znovu.')
    playlist = None
    if proposal.include_playlist_audio:
        playlist = obs_scene.playlist_snapshot(session, allow_empty=proposal.audio_kind == 'live', live=proposal.audio_kind == 'live')
        if playlist['revision'] != proposal.expected_playlist_revision:
            raise HTTPException(409, 'Playlist se změnil; načtěte jej znovu.')
    return scene['name'], playlist


async def prepare(proposal: Proposal, session: Session):
    connection, page_port, audio_port, fingerprint = _configuration(proposal)
    session.execute(text('BEGIN'))
    dataset = _dataset(session)
    scene_name, playlist = _local_snapshot(proposal, session)
    session.rollback()
    result = await obs_scene.create_scene(_input(proposal, connection, page_port, audio_port), playlist, preview=True)
    if result['outcome'] != 'preview':
        return result
    session.execute(text('BEGIN'))
    if not compare_digest(dataset, _dataset(session)) or (scene_name, playlist) != _local_snapshot(proposal, session):
        raise HTTPException(409, 'Datová sada nebo podklad scény se změnily.')
    session.rollback()
    if not compare_digest(fingerprint, _configuration(proposal)[3]):
        raise HTTPException(409, 'Připojení nebo porty OBS se změnily.')
    return Prepared(proposal, scene_name, playlist, obs_scene.SceneObservation.model_validate(result['observation']),
                    dataset, fingerprint, page_port, audio_port)


async def execute(prepared: Prepared, session: Session):
    """Execute only after a trusted caller has claimed durable authorization."""
    proposal = prepared.proposal
    connection, page_port, audio_port, fingerprint = _configuration(proposal)
    if not compare_digest(prepared.configuration, fingerprint):
        raise HTTPException(409, 'Připojení nebo porty OBS se změnily.')
    session.execute(text('BEGIN'))
    if not compare_digest(prepared.dataset, _dataset(session)) or (prepared.scene_name, prepared.playlist) != _local_snapshot(proposal, session):
        raise HTTPException(409, 'Datová sada nebo podklad scény se změnily.')
    session.rollback()
    if not compare_digest(prepared.configuration, _configuration(proposal)[3]):
        raise HTTPException(409, 'Připojení nebo porty OBS se změnily.')
    return await obs_scene.create_scene(_input(proposal, connection, page_port, audio_port), prepared.playlist, expected=prepared.observation)
