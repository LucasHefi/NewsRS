"""Explicit, guarded application of video output settings to a local OBS."""
import asyncio
import ipaddress
import threading
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from newsrs.obs_status import (CheckInput, MAX_MESSAGE, MESSAGES, ObsProblem, _boolean,
                               _dictionary, _integer, _log, _receive, _send, _string, _token)

router = APIRouter(prefix='/api/v1/obs/video', tags=['obs'])
_lock = threading.Lock()
_allowed = frozenset({'GetVersion', 'GetProfileList', 'GetStreamStatus', 'GetRecordStatus',
                      'GetVideoSettings', 'SetVideoSettings'})


class Target(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    width: int = Field(ge=128, le=4096, multiple_of=2)
    height: int = Field(ge=128, le=4096, multiple_of=2)
    fps_numerator: int = Field(ge=1, le=120000)
    fps_denominator: int = Field(ge=1, le=1001)

    @model_validator(mode='after')
    def fps_limit(self):
        if self.fps_numerator > 120 * self.fps_denominator:
            raise ValueError('Neplatná snímková frekvence.')
        return self


class VideoState(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    width: int = Field(ge=1, le=65536)
    height: int = Field(ge=1, le=65536)
    base_width: int = Field(ge=1, le=65536)
    base_height: int = Field(ge=1, le=65536)
    fps_numerator: int = Field(ge=1, le=1000000)
    fps_denominator: int = Field(ge=1, le=1000000)


class ApplyInput(CheckInput):
    target: Target
    expected: VideoState
    expected_profile: str = Field(min_length=1, max_length=500)
    confirmed: bool


class Rejected(Exception):
    pass


async def _call(ws, name, payload=None):
    if name not in _allowed:
        raise ObsProblem('invalid_response')
    ident = str(uuid4())
    data = {'requestType': name, 'requestId': ident}
    if payload is not None:
        data['requestData'] = payload
    await _send(ws, {'op': 6, 'd': data})
    response = await _receive(ws)
    data = _dictionary(response.get('d'))
    if response.get('op') != 7 or data.get('requestType') != name or data.get('requestId') != ident:
        raise ObsProblem('invalid_response')
    status = _dictionary(data.get('requestStatus'))
    if type(status.get('result')) is not bool:
        raise ObsProblem('invalid_response')
    if not status['result']:
        raise Rejected()
    return _dictionary(data.get('responseData', {}))


def _video(data):
    result = {}
    for key, source in [('width', 'outputWidth'), ('height', 'outputHeight'),
                        ('base_width', 'baseWidth'), ('base_height', 'baseHeight'),
                        ('fps_numerator', 'fpsNumerator'), ('fps_denominator', 'fpsDenominator')]:
        result[key] = _integer(data.get(source), 1000000 if key.startswith('fps_') else 65536)
        if result[key] == 0:
            raise ObsProblem('invalid_response')
    return result


async def _current(ws):
    version = await _call(ws, 'GetVersion')
    requests = version.get('availableRequests')
    if not isinstance(requests, list) or len(requests) > 10000 or not all(isinstance(x, str) and len(x) <= 500 for x in requests):
        raise ObsProblem('invalid_response')
    profile = _string((await _call(ws, 'GetProfileList')).get('currentProfileName'), 500)
    stream = _boolean((await _call(ws, 'GetStreamStatus')).get('outputActive'))
    recording = _boolean((await _call(ws, 'GetRecordStatus')).get('outputActive'))
    video = _video(await _call(ws, 'GetVideoSettings'))
    return {'profile': profile, 'stream_active': stream, 'recording_active': recording,
            'supported': 'SetVideoSettings' in requests, 'video': video}


async def exchange(data: CheckInput, applying: bool):
    sent = False
    try:
        async with asyncio.timeout(15):
            async with connect(f'ws://127.0.0.1:{data.port}', proxy=None, compression=None, logger=_log,
                               max_size=MAX_MESSAGE, max_queue=4, open_timeout=3, close_timeout=1,
                               ping_interval=None) as ws:
                hello = await _receive(ws); info = _dictionary(hello.get('d'))
                if hello.get('op') != 0 or type(info.get('rpcVersion')) is not int or info['rpcVersion'] < 1:
                    raise ObsProblem('invalid_response')
                if info.get('authentication') is None:
                    raise ObsProblem('authentication_required')
                auth = _dictionary(info['authentication'])
                token = _token(data.password.get_secret_value(), _string(auth.get('salt'), 512), _string(auth.get('challenge'), 512))
                await _send(ws, {'op': 1, 'd': {'rpcVersion': 1, 'authentication': token, 'eventSubscriptions': 0}})
                try:
                    identified = await _receive(ws)
                except ConnectionClosed:
                    raise ObsProblem('authentication') from None
                if identified.get('op') != 2 or _dictionary(identified.get('d')).get('negotiatedRpcVersion') != 1:
                    raise ObsProblem('authentication')
                before = await _current(ws)
                if not applying:
                    return {'outcome': 'preview', **before}
                if not before['supported']:
                    return {'outcome': 'unsupported', **before}
                if before['stream_active'] or before['recording_active']:
                    return {'outcome': 'output_active', **before}
                if before['profile'] != data.expected_profile or before['video'] != data.expected.model_dump():
                    return {'outcome': 'conflict', **before}
                target = data.target.model_dump()
                if all(before['video'][key] == value for key, value in target.items()):
                    return {'outcome': 'unchanged', **before}
                sent = True
                rejected = False
                try:
                    await _call(ws, 'SetVideoSettings', {'outputWidth': target['width'], 'outputHeight': target['height'],
                        'fpsNumerator': target['fps_numerator'], 'fpsDenominator': target['fps_denominator']})
                except Rejected:
                    rejected = True
                after = await _current(ws)
                if after['profile'] != before['profile']:
                    return {'outcome': 'uncertain'}
                same = (all(after['video'][key] == value for key, value in target.items())
                        and all(after['video'][key] == before['video'][key] for key in ('base_width', 'base_height')))
                if rejected and after['video'] == before['video']:
                    outcome = 'rejected'
                elif rejected or not same:
                    outcome = 'mismatch'
                else:
                    outcome = 'applied'
                return {'outcome': outcome, **after}
    except Rejected:
        if sent:
            return {'outcome': 'uncertain'}
        raise ObsProblem('request_failed') from None
    except (ObsProblem, TimeoutError, OSError, ConnectionClosed) as error:
        if sent:
            return {'outcome': 'uncertain'}
        if isinstance(error, ObsProblem):
            raise
        if isinstance(error, TimeoutError):
            raise ObsProblem('timeout') from None
        raise ObsProblem('unavailable') from None
    except Exception:
        if sent:
            return {'outcome': 'uncertain'}
        raise ObsProblem('invalid_response') from None


def _local(request: Request):
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError:
        peer = None
    unix_peer = request.client is None and getattr(request.app.state, 'unix_listener', False)
    if ((not unix_peer and (peer is None or not peer.is_loopback)) or
            any(key.lower() == 'forwarded' or key.lower().startswith('x-forwarded-') for key in request.headers)):
        raise HTTPException(403, 'Operace je dostupná jen místně.')


async def _run(data: CheckInput, request: Request, response: Response, applying: bool):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not _lock.acquire(blocking=False):
        raise HTTPException(409, 'Jiná změna nastavení OBS právě probíhá.')
    try:
        try:
            return await exchange(data, applying)
        except ObsProblem as error:
            raise HTTPException(status_code=409 if error.code == 'authentication_required' else 502,
                                detail=MESSAGES[error.code], headers={'Cache-Control': 'no-store'}) from None
    finally:
        _lock.release()


@router.post('/preview')
async def preview(data: CheckInput, request: Request, response: Response):
    return await _run(data, request, response, False)


@router.post('/apply')
async def apply(data: ApplyInput, request: Request, response: Response):
    if data.confirmed is not True:
        raise HTTPException(422, 'Potvrďte změnu obrazového nastavení.')
    return await _run(data, request, response, True)
