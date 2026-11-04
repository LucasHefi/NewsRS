"""Explicit control of a NewsRS-created OBS scene and its audio item."""
import asyncio
from hashlib import sha256
from hmac import compare_digest, new as hmac_new
import json
import re
import secrets
import threading
import time
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from newsrs.feeds import session_for_request
from newsrs.obs_playlist_sync import _settings_hash as _vlc_settings_hash
from newsrs.obs_scene import playlist_snapshot
from newsrs.obs_status import (CheckInput, MAX_MESSAGE, MESSAGES, ObsProblem, _boolean, _dictionary,
                               _integer, _log, _receive, _send, _string, _token)
from newsrs.obs_video_apply import _local
from newsrs.tracks import _canonical

router = APIRouter(prefix='/api/v1/obs/scene-control', tags=['obs'])
_lock = threading.Lock()
_tickets = {}
_secret = secrets.token_bytes(32)
_scene = re.compile(r'NewsRS scéna ([0-9a-f]{32})\Z',re.ASCII)
_allowed = frozenset({'GetSceneList','GetSceneCollectionList','GetProfileList','GetStreamStatus','GetRecordStatus',
                      'GetSceneItemList','GetSceneItemTransform','GetInputSettings','GetVideoSettings','SetCurrentProgramScene','SetSceneItemEnabled','SetInputSettings','SetSceneItemTransform'})


class Intent(CheckInput):
    model_config = ConfigDict(extra='forbid',strict=True)
    scene_name: str = Field(min_length=45,max_length=45)
    action: Literal['scene','audio_on','audio_off','resize_visual','fit_visual']
    audio_name: str | None = None
    audio_port: int | None = Field(default=None,ge=1,le=65535)
    audio_kind: Literal['hls','vlc','live'] | None = None

    @model_validator(mode='after')
    def validate_names(self):
        match=_scene.fullmatch(self.scene_name)
        if not match: raise ValueError('Neplatný název scény NewsRS.')
        evidence=(self.audio_name,self.audio_port,self.audio_kind)
        if any(x is not None for x in evidence):
            if self.audio_name!='NewsRS zvuk '+match.group(1) or self.audio_port is None or self.audio_kind is None:
                raise ValueError('Neplatný zvukový zdroj scény.')
        elif self.action in ('audio_on','audio_off'): raise ValueError('Chybí zvukový zdroj.')
        return self


class ExecuteInput(Intent):
    ticket: str = Field(min_length=43,max_length=43,pattern=r'^[A-Za-z0-9_-]{43}$')
    confirmed: bool


class Rejected(Exception): pass


async def _call(ws,name,payload=None):
    if name not in _allowed: raise ObsProblem('invalid_response')
    ident=str(uuid4()); data={'requestType':name,'requestId':ident}
    if payload is not None: data['requestData']=payload
    await _send(ws,{'op':6,'d':data}); reply=await _receive(ws); data=_dictionary(reply.get('d'))
    if reply.get('op')!=7 or data.get('requestType')!=name or data.get('requestId')!=ident: raise ObsProblem('invalid_response')
    status=_dictionary(data.get('requestStatus'))
    if type(status.get('result')) is not bool: raise ObsProblem('invalid_response')
    if not status['result']: raise Rejected()
    return _dictionary(data.get('responseData',{}))


def _digest(settings):
    try:
        value=json.dumps(settings,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')
        return hmac_new(_secret,value,sha256).hexdigest()
    except (ValueError,TypeError,UnicodeError,RecursionError): raise ObsProblem('invalid_response') from None


async def _snapshot(ws,data,playlist):
    profile=_string((await _call(ws,'GetProfileList')).get('currentProfileName'),500)
    collection=_string((await _call(ws,'GetSceneCollectionList')).get('currentSceneCollectionName'),500)
    scenes=await _call(ws,'GetSceneList'); current=scenes.get('currentProgramSceneName')
    if current is not None: current=_string(current,500)
    rows=scenes.get('scenes')
    if not isinstance(rows,list) or len(rows)>10000: raise ObsProblem('invalid_response')
    matches=[_dictionary(row) for row in rows if _dictionary(row).get('sceneName')==data.scene_name]
    if len(matches)!=1: raise ObsProblem('request_failed')
    scene_uuid=_string(matches[0].get('sceneUuid'),36)
    if not _canonical(scene_uuid): raise ObsProblem('invalid_response')
    active=_boolean((await _call(ws,'GetStreamStatus')).get('outputActive'))
    recording=_boolean((await _call(ws,'GetRecordStatus')).get('outputActive'))
    result={'profile':profile,'collection':collection,'current_scene':current,'scene_name':data.scene_name,
            'scene_uuid':scene_uuid,'stream_active':active,'recording_active':recording,'audio':None}
    items=(await _call(ws,'GetSceneItemList',{'sceneUuid':scene_uuid})).get('sceneItems')
    if not isinstance(items,list) or len(items)>10000: raise ObsProblem('invalid_response')
    # A browser input created before a canvas resize retains its original size.
    # Dimensions alone do not describe scene-item transforms or visual output.
    result['visual']={'state':'unknown'}
    visual_name='NewsRS obraz '+_scene.fullmatch(data.scene_name).group(1)
    visual=[_dictionary(item) for item in items if _dictionary(item).get('sourceName')==visual_name]
    if len(visual)==1:
        try:
            visual_uuid=_string(visual[0].get('sourceUuid'),36)
            if not _canonical(visual_uuid): raise ObsProblem('invalid_response')
            source=await _call(ws,'GetInputSettings',{'inputUuid':visual_uuid})
            settings=_dictionary(source.get('inputSettings'))
            canvas=await _call(ws,'GetVideoSettings')
            width=_integer(settings.get('width'),8192); height=_integer(settings.get('height'),8192)
            base_width=_integer(canvas.get('baseWidth'),8192); base_height=_integer(canvas.get('baseHeight'),8192)
            if source.get('inputKind')!='browser_source' or not all((width,height,base_width,base_height)):
                raise ObsProblem('invalid_response')
            result['visual']={'state':'match' if (width,height)==(base_width,base_height) else 'mismatch',
                              'width':width,'height':height,'base_width':base_width,'base_height':base_height}
            if data.action in ('resize_visual','fit_visual'):
                url=settings.get('url')
                match=re.fullmatch(r'http://127\.0\.0\.1:([0-9]{1,5})/\?newsrs_visual_scene=([0-9a-f-]{36})(?:&now_playing=1)?',url) if isinstance(url,str) else None
                if (settings.get('is_local_file') is not False or not match or not 1<=int(match.group(1))<=65535
                        or not _canonical(match.group(2))):
                    return {'outcome':'unrecognized_visual'}
                item_id=_integer(visual[0].get('sceneItemId'),2**31-1)
                result['visual_binding']={'source_uuid':visual_uuid,'item_id':item_id,'settings_hash':_digest(settings),
                    'other_settings_hash':_digest({k:v for k,v in settings.items() if k not in ('width','height')})}
                if data.action=='fit_visual':
                    transform=_dictionary((await _call(ws,'GetSceneItemTransform',{'sceneUuid':scene_uuid,'sceneItemId':item_id})).get('sceneItemTransform'))
                    required=('alignment','positionX','positionY','rotation','cropLeft','cropRight','cropTop','cropBottom',
                              'boundsType','boundsAlignment','boundsWidth','boundsHeight','cropToBounds')
                    if any(k not in transform for k in required) or not isinstance(transform['boundsType'],str):
                        raise ObsProblem('invalid_response')
                    if type(transform['cropToBounds']) is not bool or any(type(transform[k]) not in (int,float) for k in required if k not in ('boundsType','cropToBounds')):
                        raise ObsProblem('invalid_response')
                    result['visual_binding']['transform_hash']=_digest(transform)
                    result['visual_transform']=transform
        except (Rejected,ObsProblem):
            pass
    if ((data.action in ('resize_visual','fit_visual') and 'visual_binding' not in result)
            or (data.action=='fit_visual' and 'visual_transform' not in result)):
        return {'outcome':'unrecognized_visual'}
    expected_audio='NewsRS zvuk '+_scene.fullmatch(data.scene_name).group(1)
    if data.audio_name is None and any(_dictionary(item).get('sourceName')==expected_audio for item in items):
        return {'outcome':'audio_details_required'}
    if data.audio_name is not None:
        matches=[_dictionary(item) for item in items if _dictionary(item).get('sourceName')==data.audio_name]
        if len(matches)!=1: raise ObsProblem('request_failed')
        item=matches[0]; source_uuid=_string(item.get('sourceUuid'),36)
        if not _canonical(source_uuid): raise ObsProblem('invalid_response')
        item_id=_integer(item.get('sceneItemId'),2**31-1); enabled=_boolean(item.get('sceneItemEnabled'))
        source=await _call(ws,'GetInputSettings',{'inputUuid':source_uuid}); kind=_string(source.get('inputKind'),500)
        settings=_dictionary(source.get('inputSettings'))
        if data.audio_kind in ('hls','live'):
            live=data.audio_kind=='live'
            if (kind!='ffmpeg_source' or settings.get('is_local_file') is not False or settings.get('input_format')!=('mpegts' if live else 'hls')
                    or settings.get('input')!=f"http://127.0.0.1:{data.audio_port}/"+('live/audio.ts' if live else 'hls/index.m3u8')
                    or (live and settings.get('ffmpeg_options')!='probesize=32768 analyzeduration=0')):
                return {'outcome':'unrecognized_audio'}
        else:
            if kind!='vlc_source' or _vlc_settings_hash(settings,data.audio_port) is None:
                return {'outcome':'unrecognized_audio'}
            if playlist is not None:
                urls=[row['value'] for row in settings['playlist']]
                expected=[f'http://127.0.0.1:{data.audio_port}/api/v1/playlist/entries/{entry}/audio' for entry in playlist['ids']]
                if urls!=expected: return {'outcome':'playlist_changed'}
        result['audio']={'name':data.audio_name,'source_uuid':source_uuid,'scene_item_id':item_id,
                         'enabled':enabled,'kind':kind,'settings_hash':_digest(settings)}
    return result


def _playlist(session, *, live=False):
    session.execute(text('BEGIN'))
    try: return playlist_snapshot(session, allow_empty=live, live=live)
    finally: session.rollback()


async def exchange(data,session,playlist,prior=None,expires=None):
    sent=False
    try:
        async with asyncio.timeout(18):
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
                before=await _snapshot(ws,data,playlist)
                if 'outcome' in before: return before
                if prior is None:
                    if data.action=='scene' and before['audio'] is not None and before['audio']['enabled']:
                        playlist=_playlist(session, live=data.audio_kind=='live')
                        before=await _snapshot(ws,data,playlist)
                        if 'outcome' in before:return before
                    return {'outcome':'preview',**before,'_playlist':playlist}
                if before!=prior: return {'outcome':'conflict'}
                if expires is None or time.monotonic()>=expires: return {'outcome':'expired'}
                if playlist is not None:
                    try: latest=_playlist(session, live=data.audio_kind=='live')
                    except HTTPException: return {'outcome':'playlist_changed'}
                    if latest!=playlist: return {'outcome':'playlist_changed'}
                if data.action=='scene':
                    if before['current_scene']==data.scene_name: return {'outcome':'unchanged'}
                    command='SetCurrentProgramScene'; arguments={'sceneUuid':before['scene_uuid']}
                elif data.action=='resize_visual':
                    visual=before['visual']; binding=before['visual_binding']
                    if visual['state']=='match': return {'outcome':'unchanged'}
                    command='SetInputSettings'; arguments={'inputUuid':binding['source_uuid'],'overlay':True,
                        'inputSettings':{'width':visual['base_width'],'height':visual['base_height']}}
                elif data.action=='fit_visual':
                    visual=before['visual']; binding=before['visual_binding']
                    if visual['state']!='match': return {'outcome':'resize_required'}
                    target={'alignment':5,'positionX':0,'positionY':0,'rotation':0,'cropLeft':0,'cropRight':0,
                            'cropTop':0,'cropBottom':0,'cropToBounds':False,'boundsType':'OBS_BOUNDS_STRETCH',
                            'boundsAlignment':5,'boundsWidth':visual['base_width'],'boundsHeight':visual['base_height']}
                    if all(before['visual_transform'].get(k)==v for k,v in target.items()): return {'outcome':'unchanged'}
                    command='SetSceneItemTransform';arguments={'sceneUuid':before['scene_uuid'],'sceneItemId':binding['item_id'],'sceneItemTransform':target}
                else:
                    desired=data.action=='audio_on'; audio=before['audio']
                    if audio['enabled']==desired: return {'outcome':'unchanged'}
                    command='SetSceneItemEnabled'; arguments={'sceneUuid':before['scene_uuid'],'sceneItemId':audio['scene_item_id'],'sceneItemEnabled':desired}
                if time.monotonic()>=expires: return {'outcome':'expired'}
                sent=True
                try: await _call(ws,command,arguments)
                except Rejected: return {'outcome':'uncertain'}
                after=await _snapshot(ws,data,playlist)
                if 'outcome' in after or after['scene_uuid']!=before['scene_uuid'] or after['collection']!=before['collection']:
                    return {'outcome':'uncertain'}
                if data.action=='scene': valid=after['current_scene']==data.scene_name
                elif data.action=='resize_visual':
                    visual_after=after.get('visual',{}); binding_after=after.get('visual_binding',{})
                    valid=(visual_after.get('state')=='match' and visual_after.get('width')==before['visual']['base_width']
                           and visual_after.get('height')==before['visual']['base_height']
                           and binding_after.get('source_uuid')==before['visual_binding']['source_uuid']
                           and binding_after.get('item_id')==before['visual_binding']['item_id']
                           and compare_digest(binding_after.get('other_settings_hash',''),before['visual_binding']['other_settings_hash']))
                elif data.action=='fit_visual':
                    binding_after=after.get('visual_binding',{})
                    valid=(after.get('visual')==before['visual'] and binding_after.get('source_uuid')==binding['source_uuid']
                           and binding_after.get('item_id')==binding['item_id']
                           and compare_digest(binding_after.get('settings_hash',''),binding['settings_hash'])
                           and all(after.get('visual_transform',{}).get(k)==v for k,v in target.items()))
                else:
                    valid=(after['audio']['source_uuid']==before['audio']['source_uuid'] and
                           after['audio']['scene_item_id']==before['audio']['scene_item_id'] and after['audio']['enabled']==desired and
                           compare_digest(after['audio']['settings_hash'],before['audio']['settings_hash']))
                if playlist is not None:
                    try: latest=_playlist(session, live=data.audio_kind=='live')
                    except HTTPException: return {'outcome':'playlist_changed_after'}
                    if latest!=playlist: return {'outcome':'playlist_changed_after'}
                return {'outcome':'changed' if valid else 'uncertain'}
    except Rejected:
        if sent:return {'outcome':'uncertain'}
        raise ObsProblem('request_failed') from None
    except HTTPException:
        if sent:return {'outcome':'playlist_changed_after'}
        raise
    except (ObsProblem,TimeoutError,OSError,ConnectionClosed) as error:
        if sent:return {'outcome':'uncertain'}
        if isinstance(error,ObsProblem):raise
        raise ObsProblem('timeout' if isinstance(error,TimeoutError) else 'unavailable') from None
    except Exception:
        if sent:return {'outcome':'uncertain'}
        raise ObsProblem('invalid_response') from None


def _purge(now):
    for key in [k for k,v in _tickets.items() if v['expires']<=now]: del _tickets[key]


def _identity(data):
    return (data.port,data.scene_name,data.action,data.audio_name,data.audio_port,data.audio_kind)


@router.post('/preview')
async def preview(data: Intent,request: Request,response: Response,session: Session=Depends(session_for_request)):
    _local(request); response.headers['Cache-Control']='no-store'
    if not _lock.acquire(blocking=False):raise HTTPException(409,'Jiné ovládání scény právě probíhá.')
    try:
        playlist=_playlist(session, live=data.audio_kind=='live') if data.action=='audio_on' else None
        try: result=await exchange(data,session,playlist)
        except ObsProblem as error:raise HTTPException(409 if error.code=='authentication_required' else 502,MESSAGES[error.code],headers={'Cache-Control':'no-store'}) from None
        if result.get('outcome')=='preview':
            playlist=result.pop('_playlist')
            now=time.monotonic();_purge(now)
            if len(_tickets)>=128:raise HTTPException(503,'Příliš mnoho náhledů; zkuste později.')
            ticket=secrets.token_urlsafe(32)
            _tickets[ticket]={'expires':now+60,'identity':_identity(data),'snapshot':{k:v for k,v in result.items() if k!='outcome'},'playlist':playlist}
            result={**{k:v for k,v in result.items() if k not in ('visual_binding','visual_transform')},'ticket':ticket,'expires_in_seconds':60,'playlist_revision':playlist['revision'] if playlist else None}
        return result
    finally:_lock.release()


@router.post('/execute')
async def execute(data: ExecuteInput,request: Request,response: Response,session: Session=Depends(session_for_request)):
    _local(request);response.headers['Cache-Control']='no-store'
    if data.confirmed is not True:raise HTTPException(422,'Potvrďte změnu v OBS.')
    if not _lock.acquire(blocking=False):raise HTTPException(409,'Jiné ovládání scény právě probíhá.')
    try:
        now=time.monotonic();_purge(now);ticket=_tickets.pop(data.ticket,None)
        if ticket is None or ticket['identity']!=_identity(data):raise HTTPException(409,'Náhled vypršel nebo už byl použit.')
        try:return await exchange(data,session,ticket['playlist'],ticket['snapshot'],ticket['expires'])
        except ObsProblem as error:raise HTTPException(409 if error.code=='authentication_required' else 502,MESSAGES[error.code],headers={'Cache-Control':'no-store'}) from None
    finally:_lock.release()
