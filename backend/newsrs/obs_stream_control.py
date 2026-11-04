"""Explicit, one-shot control of the stream configured in local OBS."""
import asyncio
import hmac
import json
import secrets
import threading
import time
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ConfigDict, Field
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from newsrs.obs_status import (CheckInput, MAX_MESSAGE, MESSAGES, ObsProblem, _boolean, _dictionary,
                               _integer, _log, _receive, _send, _string, _token)
from newsrs.obs_video_apply import _local

router = APIRouter(prefix='/api/v1/obs/stream-control', tags=['obs'])
_lock = threading.Lock()
_tickets = {}
_ttl = 60
_service_fingerprint_key = secrets.token_bytes(32)
_allowed = frozenset({'GetVersion', 'GetProfileList', 'GetSceneCollectionList', 'GetSceneList', 'GetStreamStatus',
                      'GetStreamServiceSettings', 'StartStream', 'StopStream'})


def _now():
    return time.monotonic()


class PreviewInput(CheckInput):
    model_config = ConfigDict(extra='forbid', strict=True)
    action: Literal['start', 'stop']


class ControlInput(PreviewInput):
    ticket: str = Field(min_length=43, max_length=43, pattern=r'^[A-Za-z0-9_-]{43}$')
    confirmed: bool


class Rejected(Exception):
    pass


async def _call(ws, name):
    if name not in _allowed: raise ObsProblem('invalid_response')
    ident = str(uuid4())
    await _send(ws, {'op':6, 'd':{'requestType':name,'requestId':ident}})
    value = await _receive(ws); data = _dictionary(value.get('d'))
    if value.get('op') != 7 or data.get('requestType') != name or data.get('requestId') != ident:
        raise ObsProblem('invalid_response')
    status = _dictionary(data.get('requestStatus'))
    if type(status.get('result')) is not bool: raise ObsProblem('invalid_response')
    if not status['result']: raise Rejected()
    return _dictionary(data.get('responseData',{}))


async def _status(ws):
    status = await _call(ws,'GetStreamStatus')
    return {'active':_boolean(status.get('outputActive')),
            'reconnecting':_boolean(status.get('outputReconnecting')),
            'duration_ms':_integer(status.get('outputDuration')),
            'output_bytes':_integer(status.get('outputBytes'))}


async def _service_fingerprint(ws):
    # The response may include stream keys, URLs and account credentials. Keep
    # only an in-memory keyed digest and never reflect any of the raw settings.
    value = await _call(ws, 'GetStreamServiceSettings')
    service_type = _string(value.get('streamServiceType'), 500)
    settings = _dictionary(value.get('streamServiceSettings'))
    try:
        encoded = json.dumps([service_type, settings], sort_keys=True, ensure_ascii=False,
                             separators=(',', ':'), allow_nan=False).encode('utf-8')
        if len(encoded) > MAX_MESSAGE:
            raise ValueError()
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ObsProblem('invalid_response') from None
    return hmac.digest(_service_fingerprint_key, encoded, 'sha256')


async def _snapshot(ws, action):
    version = await _call(ws,'GetVersion'); available = version.get('availableRequests')
    if not isinstance(available,list) or len(available)>10000 or not all(isinstance(x,str) and len(x)<=500 for x in available):
        raise ObsProblem('invalid_response')
    profile = _string((await _call(ws,'GetProfileList')).get('currentProfileName'),500)
    collection = _string((await _call(ws,'GetSceneCollectionList')).get('currentSceneCollectionName'),500)
    scene = (await _call(ws,'GetSceneList')).get('currentProgramSceneName')
    if scene is not None: scene = _string(scene,500)
    status = await _status(ws)
    supported = ('StartStream' if action=='start' else 'StopStream') in available
    needs_service = (action == 'start' and supported and not status['active']
                     and not status['reconnecting'] and scene is not None)
    service_available = needs_service and 'GetStreamServiceSettings' in available
    fingerprint = await _service_fingerprint(ws) if service_available else None
    return {'profile':profile,'collection':collection,'scene':scene,'supported':supported,
            'destination_checked': service_available if needs_service else None,
            '_service_fingerprint': fingerprint, **status}


def _compatible(previous, current, action):
    if not current['supported'] or any(current[key]!=previous[key] for key in ('profile','collection','scene')):
        return False
    if current['active']!=previous['active'] or current['reconnecting']!=previous['reconnecting']:
        return False
    if action == 'start' and (not current['destination_checked'] or not previous['destination_checked']
            or not hmac.compare_digest(current['_service_fingerprint'], previous['_service_fingerprint'])):
        return False
    if action=='stop' and (current['duration_ms']<previous['duration_ms'] or current['output_bytes']<previous['output_bytes']):
        return False
    return True


async def exchange(data, previous=None, expires=None):
    sent = False
    try:
        async with asyncio.timeout(15):
            async with connect(f'ws://127.0.0.1:{data.port}',proxy=None,compression=None,logger=_log,
                               max_size=MAX_MESSAGE,max_queue=4,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
                hello=await _receive(ws); info=_dictionary(hello.get('d'))
                if hello.get('op')!=0 or type(info.get('rpcVersion')) is not int or info['rpcVersion']<1: raise ObsProblem('invalid_response')
                if info.get('authentication') is None: raise ObsProblem('authentication_required')
                auth=_dictionary(info['authentication'])
                answer=_token(data.password.get_secret_value(),_string(auth.get('salt'),512),_string(auth.get('challenge'),512))
                await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':answer,'eventSubscriptions':0}})
                try: identified=await _receive(ws)
                except ConnectionClosed: raise ObsProblem('authentication') from None
                if identified.get('op')!=2 or _dictionary(identified.get('d')).get('negotiatedRpcVersion')!=1: raise ObsProblem('authentication')
                current=await _snapshot(ws,data.action)
                if previous is None: return {'outcome':'preview',**current}
                if not _compatible(previous,current,data.action): return {'outcome':'conflict'}
                if not current['supported']: return {'outcome':'unsupported'}
                if (data.action=='start' and (current['active'] or current['reconnecting'] or current['scene'] is None)) or (data.action=='stop' and not current['active']):
                    return {'outcome':'conflict'}
                if expires is None or _now()>=expires:
                    return {'outcome':'expired'}
                sent=True
                try: await _call(ws,'StartStream' if data.action=='start' else 'StopStream')
                except Rejected: return {'outcome':'uncertain'}
                # OBS starts/stops asynchronously. Acceptance is not proof of delivery.
                status=await _status(ws)
                for _ in range(15):
                    if status['active'] == (data.action=='start') and not status['reconnecting']: break
                    await asyncio.sleep(.2); status=await _status(ws)
                return {'outcome':'observed' if status['active']==(data.action=='start') and not status['reconnecting'] else 'pending',
                        'status':status}
    except Rejected:
        if sent: return {'outcome':'uncertain'}
        raise ObsProblem('request_failed') from None
    except (ObsProblem,TimeoutError,OSError,ConnectionClosed) as error:
        if sent: return {'outcome':'uncertain'}
        if isinstance(error,ObsProblem): raise
        raise ObsProblem('timeout' if isinstance(error,TimeoutError) else 'unavailable') from None
    except Exception:
        if sent: return {'outcome':'uncertain'}
        raise ObsProblem('invalid_response') from None


def _purge(now):
    for key in [key for key,value in _tickets.items() if value['expires']<=now]:
        del _tickets[key]


def _error(error):
    return HTTPException(status_code=409 if error.code=='authentication_required' else 502,
                         detail=MESSAGES[error.code],headers={'Cache-Control':'no-store'})


@router.post('/preview')
async def preview(data: PreviewInput, request: Request, response: Response):
    _local(request); response.headers['Cache-Control']='no-store'
    if not _lock.acquire(blocking=False): raise HTTPException(409,'Jiné ovládání přenosu právě probíhá.')
    try:
        try: result=await exchange(data)
        except ObsProblem as error: raise _error(error) from None
        eligible = (result['supported'] and ((data.action=='start' and result['destination_checked'] and not result['active'] and not result['reconnecting'] and result['scene'] is not None)
                                              or (data.action=='stop' and result['active'])))
        if eligible:
            now=_now(); _purge(now)
            if len(_tickets)>=128: raise HTTPException(503,'Příliš mnoho otevřených náhledů; zkuste později.')
            ticket=secrets.token_urlsafe(32)
            _tickets[ticket]={'expires':now+_ttl,'port':data.port,'action':data.action,'snapshot':result}
            result={**result,'ticket':ticket,'expires_in_seconds':_ttl}
        return {key:value for key,value in result.items() if key != '_service_fingerprint'}
    finally: _lock.release()


@router.post('/execute')
async def execute(data: ControlInput, request: Request, response: Response):
    _local(request); response.headers['Cache-Control']='no-store'
    if data.confirmed is not True: raise HTTPException(422,'Potvrďte ovládání přenosu.')
    if not _lock.acquire(blocking=False): raise HTTPException(409,'Jiné ovládání přenosu právě probíhá.')
    try:
        now=_now(); _purge(now); item=_tickets.pop(data.ticket,None)
        if item is None or item['port']!=data.port or item['action']!=data.action:
            raise HTTPException(409,'Náhled vypršel nebo už byl použit. Načtěte nový stav OBS.')
        try: return await exchange(data,item['snapshot'],item['expires'])
        except ObsProblem as error: raise _error(error) from None
    finally: _lock.release()
