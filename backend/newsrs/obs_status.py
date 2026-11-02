"""Explicit, read-only, single-snapshot connection to local obs-websocket 5."""
import asyncio
import base64
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

router = APIRouter(prefix='/api/v1/obs', tags=['obs'])
_log = logging.getLogger('newsrs.obs.websocket.silent')
_log.disabled = True
MAX_MESSAGE = 256 * 1024
SNAPSHOT_TIMEOUT = 8
REQUESTS = ('GetVersion', 'GetStreamStatus', 'GetSceneList', 'GetVideoSettings')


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
    if request_type not in REQUESTS:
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
    return {'obs_version': _string(version.get('obsVersion')),
            'websocket_version': _string(version.get('obsWebSocketVersion')),
            'active': _boolean(status.get('outputActive')),
            'reconnecting': _boolean(status.get('outputReconnecting')),
            'duration_ms': _integer(status.get('outputDuration')),
            'output_bytes': _integer(status.get('outputBytes')),
            'skipped_frames': _integer(status.get('outputSkippedFrames')),
            'total_frames': _integer(status.get('outputTotalFrames')),
            'current_scene': current, 'scenes': scene_names,
            'scenes_truncated': len(raw_scenes) > len(scene_names),
            'width': width, 'height': height, 'fps_numerator': numerator, 'fps_denominator': denominator,
            'checked_at': datetime.now(timezone.utc).isoformat()}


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
                return {'port': port, **_summarize(*results)}
    except ObsProblem:
        raise
    except TimeoutError:
        raise ObsProblem('timeout') from None
    except (OSError, ConnectionClosed):
        raise ObsProblem('unavailable') from None
    except Exception:
        # Never expose or log arbitrary peer data, auth tokens, or request bodies.
        raise ObsProblem('invalid_response') from None


@router.post('/check')
async def check_obs(data: CheckInput, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return await get_snapshot(data.port, data.password.get_secret_value())
    except ObsProblem as error:
        raise HTTPException(status_code=409 if error.code == 'authentication_required' else 502,
                            detail=MESSAGES[error.code], headers={'Cache-Control': 'no-store', 'X-NewsRS-Obs-Error': error.code}) from None
