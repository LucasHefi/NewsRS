"""Inspect OBS VST2 filters, toggle one, or request its source's filter dialog."""
import asyncio
import hashlib
import json
import re
import threading
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import ConfigDict, Field, field_validator, model_validator
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from newsrs.obs_status import (CheckInput, MAX_MESSAGE, MESSAGES, ObsProblem, _boolean, _dictionary,
                               _integer, _log, _receive, _send, _string, _token)
from newsrs.obs_video_apply import _local

router = APIRouter(prefix='/api/v1/obs/vst', tags=['obs'])
_lock = threading.Lock()
_allowed = frozenset({'GetInputList', 'GetStreamStatus', 'GetRecordStatus', 'GetSourceFilterList',
                      'GetSourceFilter', 'SetSourceFilterEnabled', 'OpenInputFiltersDialog'})


class InspectInput(CheckInput):
    model_config = ConfigDict(extra='forbid', strict=True)
    source_name: str = Field(min_length=1, max_length=500)
    expected_source_uuid: str | None = Field(default=None, min_length=36, max_length=36)

    @field_validator('expected_source_uuid')
    @classmethod
    def expected_uuid_is_valid(cls, value):
        if value is None: return None
        try:
            if str(UUID(value)) != value: raise ValueError
        except ValueError: raise ValueError('Neplatný identifikátor zdroje.') from None
        return value

    @field_validator('source_name')
    @classmethod
    def source_is_valid(cls, value):
        if any(ord(c) == 0 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise ValueError('Neplatný název zdroje.')
        return value


class SourceBoundInput(InspectInput):
    source_uuid: str = Field(min_length=36, max_length=36)

    @field_validator('source_uuid')
    @classmethod
    def canonical_uuid(cls, value):
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except ValueError:
            raise ValueError('Neplatný identifikátor zdroje.') from None
        return value


class OpenFiltersInput(SourceBoundInput):
    confirmed: bool
    expected_input_kind: str | None = Field(default=None,min_length=1,max_length=500)
    expected_stream_active: bool | None = None
    expected_recording_active: bool | None = None

    @field_validator('expected_input_kind')
    @classmethod
    def valid_input_kind(cls,value):
        return None if value is None else InspectInput.source_is_valid(value)

    @model_validator(mode='after')
    def output_expectations(self):
        if (self.expected_stream_active is None)!=(self.expected_recording_active is None):
            raise ValueError('Očekávaný stav výstupů musí být úplný.')
        return self


class ToggleInput(SourceBoundInput):
    filter_name: str = Field(min_length=1, max_length=500)
    expected_settings_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    expected_index: int = Field(ge=0, le=10000)
    expected_enabled: bool
    expected_stream_active: bool
    expected_recording_active: bool
    enabled: bool
    confirmed: bool

    @field_validator('filter_name')
    @classmethod
    def name_is_valid(cls, value):
        return InspectInput.source_is_valid(value)


class Rejected(Exception):
    pass


async def _call(ws, name, payload=None):
    if name not in _allowed:
        raise ObsProblem('invalid_response')
    ident = str(uuid4()); data = {'requestType':name, 'requestId':ident}
    if payload is not None: data['requestData'] = payload
    await _send(ws, {'op':6, 'd':data})
    reply = await _receive(ws); data = _dictionary(reply.get('d'))
    if reply.get('op') != 7 or data.get('requestType') != name or data.get('requestId') != ident:
        raise ObsProblem('invalid_response')
    status = _dictionary(data.get('requestStatus'))
    if type(status.get('result')) is not bool: raise ObsProblem('invalid_response')
    if not status['result']: raise Rejected()
    return _dictionary(data.get('responseData', {}))


async def _source(ws, name):
    inputs = (await _call(ws, 'GetInputList')).get('inputs')
    if not isinstance(inputs, list) or len(inputs) > 10000: raise ObsProblem('invalid_response')
    matches = [_dictionary(row) for row in inputs if _dictionary(row).get('inputName') == name]
    if len(matches) != 1: raise ObsProblem('request_failed')
    row = matches[0]; source_uuid = _string(row.get('inputUuid'), 36)
    try:
        if str(UUID(source_uuid)) != source_uuid: raise ValueError
    except ValueError: raise ObsProblem('invalid_response') from None
    return {'source_uuid':source_uuid, 'source_name':name, 'input_kind':_string(row.get('inputKind'),500)}


async def _sources(ws):
    """Return only bounded input identity metadata, never source settings."""
    rows = (await _call(ws, 'GetInputList')).get('inputs')
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ObsProblem('invalid_response')
    sources = []
    names, identifiers = set(), set()
    for row in rows:
        row = _dictionary(row)
        name = _string(row.get('inputName'), 500)
        identifier = _string(row.get('inputUuid'), 36)
        kind = _string(row.get('inputKind'), 500)
        try:
            if str(UUID(identifier)) != identifier: raise ValueError
        except ValueError: raise ObsProblem('invalid_response') from None
        if name in names or identifier in identifiers: raise ObsProblem('invalid_response')
        names.add(name); identifiers.add(identifier)
        sources.append({'source_name': name, 'source_uuid': identifier, 'input_kind': kind})
    sources.sort(key=lambda item: (item['source_name'].casefold(), item['source_uuid']))
    return {'sources': sources[:500], 'truncated': len(sources) > 500}


async def _outputs(ws):
    return {'stream_active':_boolean((await _call(ws,'GetStreamStatus')).get('outputActive')),
            'recording_active':_boolean((await _call(ws,'GetRecordStatus')).get('outputActive'))}


def _view_filter(name, data):
    if data.get('filterKind') != 'vst_filter': raise ObsProblem('request_failed')
    enabled = _boolean(data.get('filterEnabled')); index = _integer(data.get('filterIndex'),10000)
    settings = _dictionary(data.get('filterSettings'))
    try:
        raw = json.dumps(settings, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')
    except (TypeError, ValueError, RecursionError): raise ObsProblem('invalid_response') from None
    plugin_path = settings.get('plugin_path', '')
    if not isinstance(plugin_path,str) or len(plugin_path)>4096 or '\0' in plugin_path:
        raise ObsProblem('invalid_response')
    plugin = re.split(r'[/\\]', plugin_path)[-1] if plugin_path else None
    if plugin is not None and (not plugin or len(plugin)>500): raise ObsProblem('invalid_response')
    return {'name':name, 'enabled':enabled, 'index':index, 'plugin':plugin,
            'settings_sha256':hashlib.sha256(raw).hexdigest()}


async def _filter(ws, source_uuid, name):
    data = await _call(ws, 'GetSourceFilter', {'sourceUuid':source_uuid, 'filterName':name})
    return _view_filter(name, data)


async def exchange(data: CheckInput, toggle: bool, open_filters: bool = False, list_sources: bool = False):
    sent = False
    try:
        async with asyncio.timeout(15):
            async with connect(f'ws://127.0.0.1:{data.port}', proxy=None, compression=None, logger=_log,
                               max_size=MAX_MESSAGE,max_queue=4,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
                hello=await _receive(ws); info=_dictionary(hello.get('d'))
                if hello.get('op') != 0 or type(info.get('rpcVersion')) is not int or info['rpcVersion'] < 1: raise ObsProblem('invalid_response')
                if info.get('authentication') is None: raise ObsProblem('authentication_required')
                auth=_dictionary(info['authentication'])
                token=_token(data.password.get_secret_value(),_string(auth.get('salt'),512),_string(auth.get('challenge'),512))
                await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':token,'eventSubscriptions':0}})
                try: identified=await _receive(ws)
                except ConnectionClosed: raise ObsProblem('authentication') from None
                if identified.get('op')!=2 or _dictionary(identified.get('d')).get('negotiatedRpcVersion')!=1: raise ObsProblem('authentication')
                if list_sources:
                    return await _sources(ws)
                source=await _source(ws,data.source_name)
                if not toggle and not open_filters and data.expected_source_uuid is not None and source['source_uuid'] != data.expected_source_uuid:
                    raise ObsProblem('source_changed')
                if open_filters:
                    if source['source_uuid'] != data.source_uuid: return {'outcome':'conflict'}
                    if data.expected_input_kind is not None and source['input_kind'] != data.expected_input_kind: return {'outcome':'conflict'}
                    if data.expected_stream_active is not None:
                        expected={'stream_active':data.expected_stream_active,'recording_active':data.expected_recording_active}
                        if await _outputs(ws) != expected: return {'outcome':'conflict'}
                    sent=True
                    await _call(ws, 'OpenInputFiltersDialog', {'inputUuid':source['source_uuid']})
                    return {'outcome':'requested'}
                outputs=await _outputs(ws)
                if not toggle:
                    rows=(await _call(ws,'GetSourceFilterList',{'sourceUuid':source['source_uuid']})).get('filters')
                    if not isinstance(rows,list) or len(rows)>1000: raise ObsProblem('invalid_response')
                    names=[_string(_dictionary(row).get('filterName'),500) for row in rows if _dictionary(row).get('filterKind')=='vst_filter']
                    if len(names)>100 or len(names)!=len(set(names)): raise ObsProblem('invalid_response')
                    filters=[await _filter(ws,source['source_uuid'],name) for name in names]
                    return {'outcome':'inspected',**source,**outputs,'filters':filters}
                if source['source_uuid']!=data.source_uuid or outputs != {'stream_active':data.expected_stream_active,'recording_active':data.expected_recording_active}:
                    return {'outcome':'conflict'}
                current=await _filter(ws,source['source_uuid'],data.filter_name)
                if current['plugin'] is None: return {'outcome':'unsupported'}
                if (current['enabled']!=data.expected_enabled or current['index']!=data.expected_index
                        or current['settings_sha256']!=data.expected_settings_sha256): return {'outcome':'conflict'}
                if data.enabled==current['enabled']: return {'outcome':'unchanged','filter':current}
                sent=True
                try:
                    await _call(ws,'SetSourceFilterEnabled',{'sourceUuid':source['source_uuid'],
                                'filterName':data.filter_name,'filterEnabled':data.enabled})
                except Rejected:
                    return {'outcome':'uncertain'}
                after=await _filter(ws,source['source_uuid'],data.filter_name)
                again=await _source(ws,data.source_name)
                if again['source_uuid']!=source['source_uuid']: return {'outcome':'uncertain'}
                if (after['enabled']!=data.enabled or after['index']!=current['index']
                        or after['settings_sha256']!=current['settings_sha256']): return {'outcome':'mismatch','filter':after}
                return {'outcome':'changed','filter':after}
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


async def _run(data, request, response, toggle, open_filters=False, list_sources=False):
    _local(request); response.headers['Cache-Control']='no-store'
    if not _lock.acquire(blocking=False): raise HTTPException(409,'Jiné ovládání efektů právě probíhá.')
    try:
        try: return await exchange(data,toggle,open_filters,list_sources)
        except ObsProblem as error:
            if error.code == 'source_changed':
                raise HTTPException(status_code=409, detail='Zdroj se mezitím změnil. Načtěte seznam zdrojů znovu.', headers={'Cache-Control':'no-store'}) from None
            raise HTTPException(status_code=409 if error.code=='authentication_required' else 502,
                                detail=MESSAGES[error.code],headers={'Cache-Control':'no-store'}) from None
    finally: _lock.release()


@router.post('/sources')
async def sources(data: CheckInput, request: Request, response: Response):
    return await _run(data,request,response,False,list_sources=True)


@router.post('/inspect')
async def inspect(data: InspectInput, request: Request, response: Response):
    return await _run(data,request,response,False)


@router.post('/toggle')
async def toggle(data: ToggleInput, request: Request, response: Response):
    if data.confirmed is not True: raise HTTPException(422,'Potvrďte změnu efektu.')
    return await _run(data,request,response,True)


@router.post('/open-filters')
async def open_filters(data: OpenFiltersInput, request: Request, response: Response):
    if data.confirmed is not True: raise HTTPException(422,'Potvrďte otevření filtrů v OBS.')
    return await _run(data,request,response,False,True)
