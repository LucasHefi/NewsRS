"""Explicit, read-only, single-snapshot connection to local obs-websocket 5."""
import asyncio
import base64
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import math
import os
from pathlib import Path
import socket as socket_module
import struct
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

router = APIRouter(prefix='/api/v1/obs', tags=['obs'])
# Keep protocol frames out of logs even if another component reconfigures the
# global logging registry. A registered logger can be re-enabled by dictConfig.
_log = logging.Logger('newsrs.obs.websocket.silent', level=logging.CRITICAL + 1)
_log.propagate = False
_log.disabled = True
MAX_MESSAGE = 256 * 1024
SNAPSHOT_TIMEOUT = 8
REQUESTS = ('GetVersion', 'GetStreamStatus', 'GetSceneList', 'GetVideoSettings')
OPTIONAL_REQUESTS = ('GetStats',)


class CheckInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    port: int = Field(default=4455, ge=1, le=65535)
    password: SecretStr

    @field_validator('password')
    @classmethod
    def validate_password(cls, value):
        password = value.get_secret_value()
        try:
            size = len(password.encode('utf-8'))
        except UnicodeError:
            raise ValueError('Neplatné heslo.') from None
        if not 1 <= size <= 1024 or '\0' in password:
            raise ValueError('Neplatné heslo.')
        return value


class ObsProblem(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


MESSAGES = {
    'unavailable': 'OBS se nepodařilo na místním portu kontaktovat.',
    'authentication': 'OBS odmítlo přístup. Zkontrolujte heslo a verzi obs-websocket.',
    'authentication_required': 'V OBS zapněte ověřování heslem pro WebSocket.',
    'timeout': 'OBS neodpovědělo v časovém limitu.',
    'invalid_response': 'OBS vrátilo neočekávanou odpověď; stav není známý.',
    'request_failed': 'OBS nedokázalo poskytnout požadované údaje; stav není známý.',
    'broker_unavailable': 'Místní čtecí služba OBS není nastavená nebo dostupná.',
    'busy': 'Místní čtecí služba OBS je zaneprázdněná.',
}


def _dictionary(value: object) -> dict:
    if not isinstance(value, dict):
        raise ObsProblem('invalid_response')
    return value


def _string(value: object, max_length: int = 200) -> str:
    if not isinstance(value, str) or not value or len(value) > max_length or any(ord(c) == 0 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
        raise ObsProblem('invalid_response')
    return value


def _integer(value: object, maximum: int = 2**63 - 1) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise ObsProblem('invalid_response')
    return value


def _boolean(value: object) -> bool:
    if type(value) is not bool:
        raise ObsProblem('invalid_response')
    return value


async def _receive(socket) -> dict:
    raw = await socket.recv()
    if not isinstance(raw, str):
        raise ObsProblem('invalid_response')
    try:
        return _dictionary(json.loads(raw))
    except (ValueError, TypeError, RecursionError):
        raise ObsProblem('invalid_response') from None


async def _send(socket, value: dict):
    await socket.send(json.dumps(value, separators=(',', ':')))


def _token(password: str, salt: str, challenge: str) -> str:
    secret = base64.b64encode(sha256((password + salt).encode('utf-8')).digest()).decode('ascii')
    return base64.b64encode(sha256((secret + challenge).encode('utf-8')).digest()).decode('ascii')


async def _request(socket, request_type: str) -> dict:
    if request_type not in REQUESTS + OPTIONAL_REQUESTS:
        raise ObsProblem('invalid_response')
    request_id = str(uuid4())
    await _send(socket, {'op': 6, 'd': {'requestType': request_type, 'requestId': request_id}})
    message = await _receive(socket)
    data = _dictionary(message.get('d'))
    if message.get('op') != 7 or data.get('requestId') != request_id or data.get('requestType') != request_type:
        raise ObsProblem('invalid_response')
    status = _dictionary(data.get('requestStatus'))
    if status.get('result') is not True:
        raise ObsProblem('request_failed')
    return _dictionary(data.get('responseData'))


def _summarize(version: dict, status: dict, scenes: dict, video: dict) -> dict[str, Any]:
    raw_scenes = scenes.get('scenes')
    if not isinstance(raw_scenes, list) or len(raw_scenes) > 10000:
        raise ObsProblem('invalid_response')
    scene_names = [_string(_dictionary(scene).get('sceneName'), 500) for scene in raw_scenes[:200]]
    current = scenes.get('currentProgramSceneName')
    if current is not None:
        current = _string(current, 500)
    width = _integer(video.get('outputWidth'), 65536)
    height = _integer(video.get('outputHeight'), 65536)
    numerator = _integer(video.get('fpsNumerator'), 1000000)
    denominator = _integer(video.get('fpsDenominator'), 1000000)
    if not width or not height or not numerator or not denominator:
        raise ObsProblem('invalid_response')
    skipped, total = _integer(status.get('outputSkippedFrames')), _integer(status.get('outputTotalFrames'))
    if skipped > total:
        raise ObsProblem('invalid_response')
    return {'obs_version': _string(version.get('obsVersion')),
            'websocket_version': _string(version.get('obsWebSocketVersion')),
            'active': _boolean(status.get('outputActive')),
            'reconnecting': _boolean(status.get('outputReconnecting')),
            'duration_ms': _integer(status.get('outputDuration')),
            'output_bytes': _integer(status.get('outputBytes')),
            'skipped_frames': skipped,
            'total_frames': total,
            'current_scene': current, 'scenes': scene_names,
            'scenes_truncated': len(raw_scenes) > len(scene_names),
            'width': width, 'height': height, 'fps_numerator': numerator, 'fps_denominator': denominator,
            'checked_at': datetime.now(timezone.utc).isoformat(), 'render_stats': None}


def _render_stats(value: object, *, broker: bool = False) -> dict[str, Any] | None:
    """Return only bounded OBS statistics; never invent unavailable values."""
    if not isinstance(value, dict):
        return None
    names = {'active_fps': 'activeFps', 'average_render_ms': 'averageFrameRenderTime',
             'render_skipped_frames': 'renderSkippedFrames', 'render_total_frames': 'renderTotalFrames',
             'output_skipped_frames': 'outputSkippedFrames', 'output_total_frames': 'outputTotalFrames'}
    values = {key: value.get(key if broker else source) for key, source in names.items()}
    for key, limit in (('active_fps', 1000), ('average_render_ms', 60000)):
        item = values[key]
        if type(item) not in (int, float) or not 0 <= item <= limit or not math.isfinite(item):
            return None
    for key in ('render_skipped_frames', 'render_total_frames', 'output_skipped_frames', 'output_total_frames'):
        item = values[key]
        if type(item) is not int or not 0 <= item <= 2**53 - 1:
            return None
    if values['render_skipped_frames'] > values['render_total_frames'] or values['output_skipped_frames'] > values['output_total_frames']:
        return None
    return values


async def get_snapshot(port: int, password: str) -> dict:
    try:
        async with asyncio.timeout(SNAPSHOT_TIMEOUT):
            # Numeric loopback only; don't use HTTP proxies or compression.
            async with connect(f'ws://127.0.0.1:{port}', proxy=None, compression=None, logger=_log,
                               max_size=MAX_MESSAGE, max_queue=4, open_timeout=3, close_timeout=1,
                               ping_interval=None) as socket:
                hello = await _receive(socket)
                data = _dictionary(hello.get('d'))
                if hello.get('op') != 0 or type(data.get('rpcVersion')) is not int or data['rpcVersion'] < 1:
                    raise ObsProblem('invalid_response')
                auth = data.get('authentication')
                if auth is None:
                    raise ObsProblem('authentication_required')
                auth = _dictionary(auth)
                salt = _string(auth.get('salt'), 512); challenge = _string(auth.get('challenge'), 512)
                token = _token(password, salt, challenge)
                await _send(socket, {'op': 1, 'd': {'rpcVersion': 1, 'authentication': token, 'eventSubscriptions': 0}})
                try:
                    identified = await _receive(socket)
                except ConnectionClosed:
                    raise ObsProblem('authentication') from None
                if identified.get('op') != 2:
                    raise ObsProblem('authentication')
                data = _dictionary(identified.get('d'))
                if data.get('negotiatedRpcVersion') != 1:
                    raise ObsProblem('invalid_response')
                results = [await _request(socket, request) for request in REQUESTS]
                available = results[0].get('availableRequests')
                stats = None
                if isinstance(available, list) and 'GetStats' in available:
                    try:
                        stats = _render_stats(await _request(socket, 'GetStats'))
                    except ObsProblem as error:
                        if error.code != 'request_failed':
                            raise
                return {'port': port, **_summarize(*results), 'render_stats': stats}
    except ObsProblem:
        raise
    except TimeoutError:
        raise ObsProblem('timeout') from None
    except (OSError, ConnectionClosed):
        raise ObsProblem('unavailable') from None
    except Exception:
        # Never expose or log arbitrary peer data, auth tokens, or request bodies.
        raise ObsProblem('invalid_response') from None


def _validated_broker_snapshot(value: object) -> dict:
    try:
        data = _dictionary(value)
        port = _integer(data['port'], 65535)
        if port == 0:
            raise ObsProblem('invalid_response')
        names = data['scenes']
        if not isinstance(names, list) or len(names) > 200:
            raise ObsProblem('invalid_response')
        result = _summarize(
            {'obsVersion': data['obs_version'], 'obsWebSocketVersion': data['websocket_version']},
            {'outputActive': data['active'], 'outputReconnecting': data['reconnecting'],
             'outputDuration': data['duration_ms'], 'outputBytes': data['output_bytes'],
             'outputSkippedFrames': data['skipped_frames'], 'outputTotalFrames': data['total_frames']},
            {'currentProgramSceneName': data['current_scene'], 'scenes': [{'sceneName': name} for name in names]},
            {'outputWidth': data['width'], 'outputHeight': data['height'],
             'fpsNumerator': data['fps_numerator'], 'fpsDenominator': data['fps_denominator']})
        checked_at = _string(data['checked_at'], 64)
        if datetime.fromisoformat(checked_at.replace('Z', '+00:00')).utcoffset() is None:
            raise ObsProblem('invalid_response')
        result.update(port=port, checked_at=checked_at, scenes_truncated=_boolean(data['scenes_truncated']))
        result['render_stats'] = _render_stats(data.get('render_stats'), broker=True)
        return result
    except (KeyError, ValueError, TypeError, RecursionError):
        raise ObsProblem('invalid_response') from None


async def get_broker_snapshot() -> dict:
    path = os.environ.get('NEWSRS_OBS_BROKER_SOCKET', '')
    if not path or not Path(path).is_absolute() or '\0' in path or len(os.fsencode(path)) > 107:
        raise ObsProblem('broker_unavailable')
    writer = None
    try:
        async with asyncio.timeout(11):
            reader, writer = await asyncio.open_unix_connection(path, limit=1024 * 1024 + 1)
            peer = writer.get_extra_info('socket')
            if not hasattr(socket_module, 'SO_PEERCRED') or not hasattr(os, 'getuid'):
                raise ObsProblem('broker_unavailable')
            credentials = peer.getsockopt(socket_module.SOL_SOCKET, socket_module.SO_PEERCRED, struct.calcsize('3i'))
            if struct.unpack('3i', credentials)[1] != os.getuid():
                raise ObsProblem('broker_unavailable')
            writer.write(b'{"operation":"snapshot"}\n')
            await writer.drain()
            raw = await reader.readline()
            if len(raw) > 1024 * 1024 or not raw.endswith(b'\n'):
                raise ObsProblem('invalid_response')
            value = _dictionary(json.loads(raw))
            if value.get('ok') is False:
                code = value.get('error')
                if not isinstance(code, str) or code not in MESSAGES:
                    raise ObsProblem('invalid_response')
                raise ObsProblem(code)
            if value.get('ok') is not True:
                raise ObsProblem('invalid_response')
            return _validated_broker_snapshot(value.get('snapshot'))
    except ObsProblem:
        raise
    except TimeoutError:
        raise ObsProblem('timeout') from None
    except (OSError, ConnectionError):
        raise ObsProblem('broker_unavailable') from None
    except (ValueError, TypeError, AttributeError, struct.error, RecursionError):
        raise ObsProblem('invalid_response') from None
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


class BrokerCheckInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


@router.post('/broker/check')
async def check_obs_broker(_data: BrokerCheckInput, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return await get_broker_snapshot()
    except ObsProblem as error:
        raise HTTPException(status_code=502, detail=MESSAGES[error.code],
                            headers={'Cache-Control': 'no-store', 'X-NewsRS-Obs-Error': error.code}) from None


@router.post('/check')
async def check_obs(data: CheckInput, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return await get_snapshot(data.port, data.password.get_secret_value())
    except ObsProblem as error:
        raise HTTPException(status_code=409 if error.code == 'authentication_required' else 502,
                            detail=MESSAGES[error.code], headers={'Cache-Control': 'no-store', 'X-NewsRS-Obs-Error': error.code}) from None
