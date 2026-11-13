"""Explicit, narrowly scoped OBS scene creation for a saved visual output.

No user OBS instance is started here. A lost response can leave a partial
result; never retry a mutating request automatically.
"""
import asyncio
import ipaddress
import math
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from newsrs.feeds import session_for_request
from newsrs.models import PlaylistRules
from newsrs.obs_status import CheckInput, MAX_MESSAGE, MESSAGES, ObsProblem, _boolean, _dictionary, _integer, _log, _receive, _send, _string, _token
from newsrs.tracks import _canonical
from newsrs.visual_media import _scene
from newsrs.playlist import _state as _playlist_state, _view as _playlist_view

router = APIRouter(prefix='/api/v1/obs', tags=['obs'])
_TIMEOUT = 12
_READ_REQUESTS = frozenset({'GetInputKindList', 'GetVideoSettings', 'GetSceneList', 'GetInputList',
                            'GetInputSettings', 'GetSourceActive', 'GetMediaInputStatus',
                            'GetProfileList', 'GetSceneCollectionList', 'GetStreamStatus', 'GetRecordStatus'})
_WRITE_REQUESTS = frozenset({'CreateScene', 'CreateInput', 'SetInputSettings'})


class SceneInput(CheckInput):
    model_config = ConfigDict(extra='forbid', strict=True)
    visual_scene_id: str = Field(min_length=36, max_length=36)
    operation_id: str = Field(min_length=36, max_length=36)
    page_port: int = Field(ge=1, le=65535)
    show_current: bool = False
    include_playlist_audio: bool = False
    audio_port: int | None = Field(default=None, ge=1, le=65535)
    audio_kind: Literal['vlc', 'hls', 'live'] = 'vlc'

    @field_validator('visual_scene_id', 'operation_id')
    @classmethod
    def valid_id(cls, value):
        if not _canonical(value):
            raise ValueError('Neplatný identifikátor.')
        return value

    @model_validator(mode='after')
    def audio_port_requires_audio(self):
        if self.audio_port is not None and not self.include_playlist_audio:
            raise ValueError('Zvukový port vyžaduje zvukový zdroj.')
        if self.audio_kind in ('hls', 'live') and (not self.include_playlist_audio or self.audio_port is None):
            raise ValueError('Zvukový most vyžaduje zvukový zdroj a port mostu.')
        return self


class RequestRejected(Exception):
    pass


class SceneObservation(BaseModel):
    """Bounded, non-secret OBS state for a reviewed scene-creation request."""
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    profile: str = Field(min_length=1, max_length=500)
    collection: str = Field(min_length=1, max_length=500)
    current_scene: str | None = Field(max_length=500)
    stream_active: bool
    recording_active: bool
    width: int = Field(ge=1, le=8192)
    height: int = Field(ge=1, le=8192)


async def _observation(socket, width, height, current_scene):
    return SceneObservation(
        profile=_string((await _call(socket, 'GetProfileList')).get('currentProfileName'), 500),
        collection=_string((await _call(socket, 'GetSceneCollectionList')).get('currentSceneCollectionName'), 500),
        current_scene=current_scene,
        stream_active=_boolean((await _call(socket, 'GetStreamStatus')).get('outputActive')),
        recording_active=_boolean((await _call(socket, 'GetRecordStatus')).get('outputActive')),
        width=width, height=height)


async def _call(socket, kind, payload=None):
    if kind not in _READ_REQUESTS | _WRITE_REQUESTS:
        raise ObsProblem('invalid_response')
    ident = str(uuid4())
    data = {'requestType': kind, 'requestId': ident}
    if payload is not None:
        data['requestData'] = payload
    await _send(socket, {'op': 6, 'd': data})
    value = await _receive(socket)
    data = _dictionary(value.get('d'))
    if value.get('op') != 7 or data.get('requestType') != kind or data.get('requestId') != ident:
        raise ObsProblem('invalid_response')
    status = _dictionary(data.get('requestStatus'))
    if type(status.get('result')) is not bool:
        raise ObsProblem('invalid_response')
    if not status['result']:
        raise RequestRejected()
    return _dictionary(data.get('responseData', {}))


def _names(data, key, field):
    rows = data.get(key)
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ObsProblem('invalid_response')
    return [_string(_dictionary(row).get(field), 500) for row in rows]


async def _identify(socket, password):
    hello = await _receive(socket); hello_data = _dictionary(hello.get('d'))
    if hello.get('op') != 0 or type(hello_data.get('rpcVersion')) is not int or hello_data['rpcVersion'] < 1:
        raise ObsProblem('invalid_response')
    auth = hello_data.get('authentication')
    if auth is None: raise ObsProblem('authentication_required')
    auth = _dictionary(auth)
    token = _token(password.get_secret_value(), _string(auth.get('salt'), 512), _string(auth.get('challenge'), 512))
    await _send(socket, {'op': 1, 'd': {'rpcVersion': 1, 'authentication': token, 'eventSubscriptions': 0}})
    try: identified = await _receive(socket)
    except ConnectionClosed: raise ObsProblem('authentication') from None
    if identified.get('op') != 2 or _dictionary(identified.get('d')).get('negotiatedRpcVersion') != 1:
        raise ObsProblem('authentication')


async def _input_kinds(socket):
    kinds = (await _call(socket, 'GetInputKindList')).get('inputKinds')
    if not isinstance(kinds, list) or len(kinds) > 10000 or not all(isinstance(x, str) and len(x) <= 500 for x in kinds):
        raise ObsProblem('invalid_response')
    return kinds


async def scene_capabilities(data: CheckInput):
    """Read only supported source kinds; no scene or source is created."""
    try:
        async with asyncio.timeout(_TIMEOUT):
            async with connect(f'ws://127.0.0.1:{data.port}', proxy=None, compression=None, logger=_log,
                               max_size=MAX_MESSAGE, max_queue=4, open_timeout=3, close_timeout=1,
                               ping_interval=None) as socket:
                await _identify(socket, data.password)
                kinds = await _input_kinds(socket)
                return {'browser_source': 'browser_source' in kinds, 'vlc_source': 'vlc_source' in kinds,
                        'ffmpeg_source': 'ffmpeg_source' in kinds}
    except RequestRejected:
        raise ObsProblem('request_failed') from None
    except ObsProblem:
        raise
    except TimeoutError:
        raise ObsProblem('timeout') from None
    except (OSError, ConnectionClosed):
        raise ObsProblem('unavailable') from None
    except Exception:
        raise ObsProblem('invalid_response') from None


async def create_scene(data: SceneInput, playlist: dict | None = None, *,
                       preview: bool = False, expected: SceneObservation | None = None):
    # Deterministic names make a repeated operation detectable without deleting
    # any existing OBS source. They do not prove ownership of a matching name.
    suffix = data.operation_id.replace('-', '')
    scene_name = 'NewsRS scéna ' + suffix
    input_name = 'NewsRS obraz ' + suffix
    audio_name = 'NewsRS zvuk ' + suffix
    details = {'scene_name': scene_name, 'input_name': input_name}
    if playlist is not None:
        details['audio_name'] = audio_name
    phase = 'before_write'
    try:
        async with asyncio.timeout(_TIMEOUT):
            async with connect(f'ws://127.0.0.1:{data.port}', proxy=None, compression=None, logger=_log,
                               max_size=MAX_MESSAGE, max_queue=4, open_timeout=3, close_timeout=1,
                               ping_interval=None) as socket:
                await _identify(socket, data.password)
                kinds = await _input_kinds(socket)
                if 'browser_source' not in kinds:
                    return {'outcome': 'unsupported', **details}
                audio_source_kind = 'vlc_source' if data.audio_kind == 'vlc' else 'ffmpeg_source'
                if playlist is not None and audio_source_kind not in kinds:
                    return {'outcome': 'audio_unsupported', **details}
                video = await _call(socket, 'GetVideoSettings')
                width = _integer(video.get('baseWidth'), 8192); height = _integer(video.get('baseHeight'), 8192)
                if not width or not height: raise ObsProblem('invalid_response')
                scene_list = await _call(socket, 'GetSceneList')
                scenes = _names(scene_list, 'scenes', 'sceneName')
                inputs = _names(await _call(socket, 'GetInputList'), 'inputs', 'inputName')
                if scene_name in scenes or input_name in inputs or (playlist is not None and audio_name in inputs):
                    return {'outcome': 'already_exists', **details}
                if preview or expected is not None:
                    if 'currentProgramSceneName' not in scene_list:
                        raise ObsProblem('invalid_response')
                    current_scene = scene_list.get('currentProgramSceneName')
                    if current_scene is not None:
                        current_scene = _string(current_scene, 500)
                    observed = await _observation(socket, width, height, current_scene)
                    if expected is not None and observed != expected:
                        return {'outcome': 'conflict', **details}
                    if preview:
                        return {'outcome': 'preview', **details, 'observation': observed.model_dump()}
                phase = 'scene_sent'
                try: await _call(socket, 'CreateScene', {'sceneName': scene_name})
                except RequestRejected:
                    return {'outcome': 'scene_rejected', **details}
                phase = 'input_sent'
                url = f'http://127.0.0.1:{data.page_port}/?newsrs_visual_scene={data.visual_scene_id}'
                if data.show_current: url += '&now_playing=1'
                try:
                    await _call(socket, 'CreateInput', {'sceneName': scene_name, 'inputName': input_name,
                        'inputKind': 'browser_source', 'inputSettings': {'is_local_file': False, 'url': url,
                        'width': width, 'height': height, 'reroute_audio': False, 'webpage_control_level': 0},
                        'sceneItemEnabled': True})
                except RequestRejected:
                    return {'outcome': 'input_rejected', **details}
                if playlist is not None:
                    phase = 'audio_sent'
                    audio_port = data.audio_port or data.page_port
                    if data.audio_kind in ('hls', 'live'):
                        live = data.audio_kind == 'live'
                        settings = {'is_local_file': False, 'input': f'http://127.0.0.1:{audio_port}/'+('live/audio.ts' if live else 'hls/index.m3u8'),
                                    'input_format': 'mpegts' if live else 'hls', 'restart_on_activate': True, 'close_when_inactive': True}
                        if live: settings['ffmpeg_options'] = 'probesize=32768 analyzeduration=0'
                    else:
                        urls = [{'value': f'http://127.0.0.1:{audio_port}/api/v1/playlist/entries/{entry_id}/audio'}
                                for entry_id in playlist['ids']]
                        settings = {'playlist': urls, 'loop': False, 'shuffle': False, 'playback_behavior': 'stop_restart'}
                    try:
                        await _call(socket, 'CreateInput', {'sceneName': scene_name, 'inputName': audio_name,
                            'inputKind': audio_source_kind, 'inputSettings': settings, 'sceneItemEnabled': False})
                    except RequestRejected:
                        return {'outcome': 'audio_rejected', **details}
                snapshot = {'playlist_revision': playlist['revision'], 'playlist_entries': len(playlist['ids'])} if playlist is not None else {}
                return {'outcome': 'created', **details, **snapshot, 'width': width, 'height': height}
    except RequestRejected:
        raise ObsProblem('request_failed') from None
    except (TimeoutError, OSError, ConnectionClosed, ObsProblem) as error:
        if phase != 'before_write':
            return {'outcome': 'unknown', **details}
        if isinstance(error, ObsProblem): raise
        if isinstance(error, TimeoutError): raise ObsProblem('timeout') from None
        raise ObsProblem('unavailable') from None
    except Exception:
        if phase != 'before_write':
            return {'outcome': 'unknown', **details}
        raise ObsProblem('invalid_response') from None


def playlist_snapshot(session: Session, *, allow_empty: bool = False, live: bool = False):
    """Read a complete, currently playable playlist under the caller's transaction."""
    view = _playlist_view(session, _playlist_state(session))
    entries = view['entries']
    rules = session.get(PlaylistRules, 'main') if live else None
    skip_invalid = bool(rules.skip_invalid) if rules else False
    validity = [all(entry[key] for key in ('approved', 'source_current', 'lyric_current', 'file_present')) for entry in entries]
    if ((not entries and not allow_empty) or len(entries) > 1000
            or any(not _canonical(entry['id']) or not math.isfinite(entry['duration_seconds']) or entry['duration_seconds'] <= 0 for entry in entries)
            or (not skip_invalid and not all(validity))):
        raise HTTPException(409, 'Playlist je prázdný nebo některá skladba vyžaduje kontrolu.')
    result = {'revision': view['revision'], 'ids': [entry['id'] for entry in entries]}
    if live:
        result.update(validity=validity, skip_invalid=skip_invalid, rules_revision=rules.revision if rules else 0)
    return result


@router.post('/create-visual-scene')
async def create_visual_scene(data: SceneInput, request: Request, response: Response,
                              session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    try: peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError: peer = None
    if peer is None or not peer.is_loopback:
        raise HTTPException(403, 'Operace je dostupná jen místně.')
    session.execute(text('BEGIN'))
    _scene(session, data.visual_scene_id)
    playlist = None
    if data.include_playlist_audio:
        playlist = playlist_snapshot(session, allow_empty=data.audio_kind == 'live', live=data.audio_kind == 'live')
    session.rollback()  # Do not hold a read transaction across the OBS exchange.
    try:
        return await create_scene(data, playlist)
    except ObsProblem as error:
        raise HTTPException(status_code=409 if error.code == 'authentication_required' else 502,
                            detail=MESSAGES[error.code], headers={'Cache-Control': 'no-store'}) from None
