"""Explicit two-step synchronization of a stopped NewsRS VLC input.

No OBS process is started. The application cannot make the OBS and SQLite
checks atomic; a lost write response must never be retried automatically.
"""
import asyncio
from hashlib import sha256
from hmac import compare_digest, new as hmac_new
import ipaddress
import json
import re
import secrets
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from newsrs.feeds import session_for_request
from newsrs.obs_scene import RequestRejected, _call, playlist_snapshot
from newsrs.obs_status import CheckInput, MAX_MESSAGE, MESSAGES, ObsProblem, _dictionary, _log, _receive, _send, _string, _token
from newsrs.tracks import _canonical

router = APIRouter(prefix='/api/v1/obs', tags=['obs'])
_NAME = re.compile(r'NewsRS zvuk [0-9a-f]{32}\Z', re.ASCII)
_SHA256 = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
_PATH = re.compile(r'/api/v1/playlist/entries/([0-9a-f-]{36})/audio\Z', re.ASCII)
_STOPPED = frozenset({'OBS_MEDIA_STATE_NONE', 'OBS_MEDIA_STATE_STOPPED', 'OBS_MEDIA_STATE_ENDED'})
_SETTINGS_KEY = secrets.token_bytes(32)


class SyncInput(CheckInput):
    model_config = ConfigDict(extra='forbid', strict=True)
    input_name: str = Field(min_length=44, max_length=44)
    audio_port: int = Field(ge=1, le=65535)
    phase: Literal['inspect', 'apply']
    expected_input_uuid: str | None = None
    expected_settings_hash: str | None = None
    expected_playlist_revision: int | None = Field(default=None, ge=0)

    @field_validator('input_name')
    @classmethod
    def input_name_valid(cls, value):
        if not _NAME.fullmatch(value): raise ValueError('Neplatný název zvukového zdroje NewsRS.')
        return value

    @model_validator(mode='after')
    def evidence_valid(self):
        evidence = (self.expected_input_uuid, self.expected_settings_hash, self.expected_playlist_revision)
        if self.phase == 'inspect':
            if any(value is not None for value in evidence): raise ValueError('Kontrola nemá obsahovat údaje předchozího výsledku.')
        elif (not self.expected_input_uuid or not _canonical(self.expected_input_uuid)
              or not self.expected_settings_hash or not _SHA256.fullmatch(self.expected_settings_hash)
              or self.expected_playlist_revision is None):
            raise ValueError('Aktualizace vyžaduje předchozí kontrolu.')
        return self


def _settings_hash(settings, port):
    """Reject arbitrary sources: only the known loopback audio route is allowed."""
    playlist = settings.get('playlist')
    if not isinstance(playlist, list) or not playlist or len(playlist) > 1000:
        return None
    for entry in playlist:
        if not isinstance(entry, dict) or not set(entry) <= {'value', 'selected', 'hidden'}:
            return None
        if any(key in entry and type(entry[key]) is not bool for key in ('selected', 'hidden')):
            return None
        value = entry.get('value')
        if not isinstance(value, str) or len(value) > 200:
            return None
        try:
            url = urlsplit(value)
            found = _PATH.fullmatch(url.path)
            if (url.scheme != 'http' or url.netloc != f'127.0.0.1:{port}' or url.query or url.fragment
                or found is None or not _canonical(found.group(1))):
                return None
        except ValueError:
            return None
    # Only playlist is changed, but hash all visible settings so user edits
    # between inspect and apply invalidate the earlier inspection.
    try:
        serialized = json.dumps(settings, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
        return hmac_new(_SETTINGS_KEY, serialized.encode('utf-8'), sha256).hexdigest()
    except (ValueError, TypeError, UnicodeError, RecursionError):
        return None


async def _sync(data: SyncInput, snapshot, session: Session):
    sent = False
    try:
        async with asyncio.timeout(12):
            async with connect(f'ws://127.0.0.1:{data.port}', proxy=None, compression=None, logger=_log,
                               max_size=MAX_MESSAGE, max_queue=4, open_timeout=3, close_timeout=1,
                               ping_interval=None) as socket:
                hello = await _receive(socket); hello_data = _dictionary(hello.get('d'))
                if hello.get('op') != 0 or type(hello_data.get('rpcVersion')) is not int or hello_data['rpcVersion'] < 1:
                    raise ObsProblem('invalid_response')
                auth = hello_data.get('authentication')
                if auth is None: raise ObsProblem('authentication_required')
                auth = _dictionary(auth)
                token = _token(data.password.get_secret_value(), _string(auth.get('salt'), 512), _string(auth.get('challenge'), 512))
                await _send(socket, {'op': 1, 'd': {'rpcVersion': 1, 'authentication': token, 'eventSubscriptions': 0}})
                try: identified = await _receive(socket)
                except ConnectionClosed: raise ObsProblem('authentication') from None
                if identified.get('op') != 2 or _dictionary(identified.get('d')).get('negotiatedRpcVersion') != 1:
                    raise ObsProblem('authentication')
                items = (await _call(socket, 'GetInputList')).get('inputs')
                if not isinstance(items, list) or len(items) > 10000: raise ObsProblem('invalid_response')
                matches = [item for item in items if isinstance(item, dict) and item.get('inputName') == data.input_name]
                if len(matches) != 1: return {'outcome': 'not_found'}
                match = matches[0]
                input_uuid = match.get('inputUuid')
                if match.get('inputKind') != 'vlc_source' or not isinstance(input_uuid, str) or not _canonical(input_uuid):
                    return {'outcome': 'unsupported'}
                if data.phase == 'apply' and input_uuid != data.expected_input_uuid:
                    return {'outcome': 'changed'}
                current = await _call(socket, 'GetInputSettings', {'inputUuid': input_uuid})
                if current.get('inputKind') != 'vlc_source': return {'outcome': 'unsupported'}
                settings = _dictionary(current.get('inputSettings'))
                digest = _settings_hash(settings, data.audio_port)
                if digest is None: return {'outcome': 'unrecognized_settings'}
                active = await _call(socket, 'GetSourceActive', {'sourceUuid': input_uuid})
                if type(active.get('videoActive')) is not bool or type(active.get('videoShowing')) is not bool:
                    raise ObsProblem('invalid_response')
                if active['videoActive'] or active['videoShowing']: return {'outcome': 'active'}
                media = await _call(socket, 'GetMediaInputStatus', {'inputUuid': input_uuid})
                if not isinstance(media.get('mediaState'), str): raise ObsProblem('invalid_response')
                if media['mediaState'] not in _STOPPED: return {'outcome': 'active'}
                if data.phase == 'inspect':
                    return {'outcome': 'ready', 'input_uuid': input_uuid, 'settings_hash': digest,
                            'playlist_revision': snapshot['revision'], 'previous_count': len(settings['playlist']),
                            'new_count': len(snapshot['ids'])}
                if not compare_digest(digest, data.expected_settings_hash) or snapshot['revision'] != data.expected_playlist_revision:
                    return {'outcome': 'changed'}
                # Recheck on a new SQLite snapshot immediately before the OBS
                # command. OBS itself offers no atomic check-and-set here.
                session.execute(text('BEGIN'))
                try:
                    latest = playlist_snapshot(session)
                finally:
                    session.rollback()
                if latest != snapshot:
                    return {'outcome': 'changed'}
                urls = [{'value': f"http://127.0.0.1:{data.audio_port}/api/v1/playlist/entries/{entry}/audio"} for entry in latest['ids']]
                sent = True
                try:
                    await _call(socket, 'SetInputSettings', {'inputUuid': input_uuid, 'inputSettings': {'playlist': urls}, 'overlay': True})
                except RequestRejected:
                    return {'outcome': 'rejected'}
                verify = await _call(socket, 'GetInputSettings', {'inputUuid': input_uuid})
                verified_settings = _dictionary(verify.get('inputSettings'))
                # OBS may add metadata to rows, so compare their validated URLs.
                verified_hash = _settings_hash(verified_settings, data.audio_port)
                if (verify.get('inputKind') != 'vlc_source' or verified_hash is None
                    or [entry['value'] for entry in verified_settings['playlist']] != [entry['value'] for entry in urls]):
                    return {'outcome': 'unknown'}
                return {'outcome': 'applied', 'playlist_revision': latest['revision'], 'new_count': len(urls)}
    except RequestRejected:
        if sent: return {'outcome': 'unknown'}
        raise ObsProblem('request_failed') from None
    except HTTPException:
        if sent: return {'outcome': 'unknown'}
        return {'outcome': 'changed'}
    except (TimeoutError, OSError, ConnectionClosed, ObsProblem) as error:
        if sent: return {'outcome': 'unknown'}
        if isinstance(error, ObsProblem): raise
        if isinstance(error, TimeoutError): raise ObsProblem('timeout') from None
        raise ObsProblem('unavailable') from None
    except Exception:
        if sent: return {'outcome': 'unknown'}
        raise ObsProblem('invalid_response') from None


@router.post('/sync-playlist')
async def sync_playlist(data: SyncInput, request: Request, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    try: peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError: peer = None
    if peer is None or not peer.is_loopback:
        raise HTTPException(403, 'Operace je dostupná jen místně.')
    session.execute(text('BEGIN'))
    snapshot = playlist_snapshot(session)
    session.rollback()
    try:
        return await _sync(data, snapshot, session)
    except ObsProblem as error:
        raise HTTPException(409 if error.code == 'authentication_required' else 502, MESSAGES[error.code],
                            headers={'Cache-Control': 'no-store'}) from None
