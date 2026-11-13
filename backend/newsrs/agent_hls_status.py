"""Scoped, dataset-checked reads of the local UI's HLS bridge."""
from hashlib import sha256
import json,time
from typing import Literal
import httpx
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from newsrs.agent_local_m3u import ui_port
from newsrs.db import default_database_path
from newsrs.music_styles import canonical_id
from newsrs.prompt_transfer import _unique_pairs

MAX_BYTES=16384
class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    status:Literal['running','stopped']
    port:int|None=Field(ge=1,le=65535)
    epoch:str=Field(pattern=r'^[0-9a-f]{32}$',min_length=32,max_length=32)
    effect_enabled:bool|None
    observed_at:float=Field(ge=0,allow_inf_nan=False)
    @model_validator(mode='after')
    def coherent(self):
        if self.status=='running' and (self.port is None or self.effect_enabled is None):raise ValueError('Invalid bridge status')
        if self.status=='stopped' and (self.port is not None or self.effect_enabled is not None):raise ValueError('Invalid bridge status')
        return self
class InternalContext(Context):
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)

class LocalCapabilities(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    available:bool
    platform:Literal['windows']|None=None
    @model_validator(mode='after')
    def coherent(self):
        if self.platform=='windows' and not self.available:raise ValueError('Invalid capability')
        return self

class Capabilities(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['observed','changed']
    available:bool|None=None
    platform:Literal['windows']|None=None
    @model_validator(mode='after')
    def coherent(self):
        if self.state=='observed':
            if self.available is None or (self.platform=='windows' and not self.available):raise ValueError('Invalid capability')
        elif self.available is not None or self.platform is not None:raise ValueError('Unexpected capability')
        return self
class Manifest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['ready','stopped','changed','not_ready','unavailable']
    revision:int|None=Field(default=None,ge=0,le=2**53-1)
    entries:int|None=Field(default=None,ge=1,le=1000)
    @model_validator(mode='after')
    def coherent(self):
        if self.state=='ready':
            if self.revision is None or self.entries is None:raise ValueError('Invalid manifest status')
        elif self.revision is not None or self.entries is not None:raise ValueError('Invalid manifest status')
        return self
class Live(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['ready','stopped','changed','unavailable']
    phase:Literal['idle','starting','resetting','sending','waiting','waiting_invalid','failed','busy']|None=None
    entry_id:str|None=None
    skipped:int|None=Field(default=None,ge=0,le=1000)
    last_skipped_entry_id:str|None=None
    @field_validator('entry_id','last_skipped_entry_id')
    @classmethod
    def valid_ids(cls,value):return canonical_id(value) if value is not None else None
    @model_validator(mode='after')
    def coherent(self):
        if self.state=='ready':
            if self.phase is None or self.skipped is None or (self.phase=='sending')!=(self.entry_id is not None) or (self.skipped>0)!=(self.last_skipped_entry_id is not None):raise ValueError('Invalid live status')
        elif any(value is not None for value in (self.phase,self.entry_id,self.skipped,self.last_skipped_entry_id)):raise ValueError('Unexpected live status')
        return self

class BridgeObservationSample(BaseModel):
    @model_validator(mode='after')
    def consistent_bridge(self):
        state=self.observation.state
        if state!='changed' and (self.bridge.status=='stopped')!=(state=='stopped'):
            raise ValueError('Observation contradicts bridge state')
        return self

class ManifestSample(BridgeObservationSample):
    model_config=ConfigDict(extra='forbid',strict=True)
    bridge:Context
    observation:Manifest

class LiveSample(BridgeObservationSample):
    model_config=ConfigDict(extra='forbid',strict=True)
    bridge:Context
    observation:Live

class Control(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['idle','playing','stopped','unavailable','changed']
    entry_id:str|None=None
    playback_id:str|None=Field(default=None,pattern=r'^[0-9a-f]{32}$',min_length=32,max_length=32)
    skip_pending:bool|None=None
    @field_validator('entry_id')
    @classmethod
    def valid_entry(cls,value):return canonical_id(value) if value is not None else None
    @model_validator(mode='after')
    def coherent(self):
        fields=(self.entry_id,self.playback_id,self.skip_pending)
        if self.state=='playing':
            if any(value is None for value in fields):raise ValueError('Invalid playback control')
        elif any(value is not None for value in fields):raise ValueError('Unexpected playback control')
        return self

class EffectControl(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['inactive','active','stopped','unavailable','changed']
    session_id:str|None=Field(default=None,pattern=r'^[0-9a-f]{32}$',min_length=32,max_length=32)
    bypassed:bool|None=None
    pending:bool|None=None
    @model_validator(mode='after')
    def coherent(self):
        fields=(self.session_id,self.bypassed,self.pending)
        if self.state=='active':
            if any(value is None for value in fields):raise ValueError('Invalid effect control')
        elif any(value is not None for value in fields):raise ValueError('Unexpected effect control')
        return self

class EffectStatus(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['disabled','ready','resetting','active','fallback','failed','stopped','unavailable','changed']
    latency_frames:int|None=Field(default=None,ge=0,le=480000)
    clipped_samples:int|None=Field(default=None,ge=0,le=2**53-1)
    @model_validator(mode='before')
    @classmethod
    def complete_observation(cls,value):
        if isinstance(value,dict) and value.get('state') in ('disabled','ready','resetting','active','fallback','failed') and not {'latency_frames','clipped_samples'} <= value.keys():
            raise ValueError('Incomplete effect status')
        return value
    @model_validator(mode='after')
    def coherent(self):
        if self.state in ('disabled','ready','resetting','active','fallback','failed'):
            if self.clipped_samples is None:raise ValueError('Missing clipped sample count')
        elif self.latency_frames is not None or self.clipped_samples is not None:raise ValueError('Unexpected effect status')
        return self

class ControlSample(BridgeObservationSample):
    model_config=ConfigDict(extra='forbid',strict=True)
    bridge:Context
    observation:Control

class EffectControlSample(BridgeObservationSample):
    model_config=ConfigDict(extra='forbid',strict=True)
    bridge:Context
    observation:EffectControl

class EffectStatusSample(BridgeObservationSample):
    model_config=ConfigDict(extra='forbid',strict=True)
    bridge:Context
    observation:EffectStatus

class CapabilitiesSample(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    bridge:Context
    observation:Capabilities

def _dataset_tag():
    try:
        path=default_database_path().resolve(strict=True);database=path.stat();directory=path.parent.stat()
        return sha256(f'{directory.st_dev}:{directory.st_ino}:{database.st_dev}:{database.st_ino}'.encode('ascii')).hexdigest()
    except (OSError,ValueError,RuntimeError):raise HTTPException(503,'Datovou složku mostu nelze ověřit.') from None

def _read(path,model):
    port=ui_port()
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{port}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(7,connect=2)) as client:
            with client.stream('GET',path,headers={'Accept-Encoding':'identity'}) as response:
                if response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity' or response.headers.get('content-type','').split(';',1)[0].strip().lower()!='application/json':raise ValueError('Invalid response')
                raw=bytearray()
                for part in response.iter_raw():
                    raw.extend(part)
                    if len(raw)>MAX_BYTES:raise ValueError('Response too large')
        data=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Invalid number')))
        return model.model_validate(data)
    except (httpx.HTTPError,ValueError,TypeError,UnicodeError,RecursionError):
        raise HTTPException(503,'Stav místního mostu není dostupný nebo jej nelze ověřit.') from None

def context():
    value=_read('/api/v1/obs/hls-bridge/agent-context',InternalContext)
    if value.dataset_tag!=_dataset_tag() or not 0<=time.time()-value.observed_at<=9:raise HTTPException(409,'Místní rozhraní používá jiná data nebo jeho stav zastaral.')
    return Context.model_validate(value.model_dump(exclude={'dataset_tag'}))

def _sample(model,bridge,observation):
    try:return model(bridge=bridge,observation=observation)
    except ValueError:raise HTTPException(503,'Stav místního mostu si odporuje a nelze jej ověřit.') from None

def manifest():
    before=context();value=_read('/api/v1/obs/hls-bridge/check-playlist',Manifest);after=context()
    if before.model_dump(exclude={'observed_at'})!=after.model_dump(exclude={'observed_at'}):value=Manifest(state='changed')
    return _sample(ManifestSample,after,value)

def live():
    before=context();value=_read('/api/v1/obs/hls-bridge/live-status',Live);after=context()
    if before.model_dump(exclude={'observed_at'})!=after.model_dump(exclude={'observed_at'}):value=Live(state='changed')
    return _sample(LiveSample,after,value)

def control():
    before=context();value=_read('/api/v1/obs/hls-bridge/live-control',Control);after=context()
    if before.model_dump(exclude={'observed_at'})!=after.model_dump(exclude={'observed_at'}):value=Control(state='changed')
    return _sample(ControlSample,after,value)

def effect_control():
    before=context();value=_read('/api/v1/obs/hls-bridge/live-effect-control',EffectControl);after=context()
    if before.model_dump(exclude={'observed_at'})!=after.model_dump(exclude={'observed_at'}):value=EffectControl(state='changed')
    return _sample(EffectControlSample,after,value)

def effect_status():
    before=context();value=_read('/api/v1/obs/hls-bridge/live-effect-status',EffectStatus);after=context()
    if before.model_dump(exclude={'observed_at'})!=after.model_dump(exclude={'observed_at'}):value=EffectStatus(state='changed')
    return _sample(EffectStatusSample,after,value)

def capabilities():
    before=context();value=_read('/api/v1/obs/hls-bridge/capabilities',LocalCapabilities);after=context()
    if before.model_dump(exclude={'observed_at'})!=after.model_dump(exclude={'observed_at'}):
        return CapabilitiesSample(bridge=after,observation=Capabilities(state='changed'))
    return CapabilitiesSample(bridge=after,observation=Capabilities(state='observed',**value.model_dump()))
