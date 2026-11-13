"""Bounded, scoped read models for workflow, history and local telemetry."""
from datetime import datetime,timezone
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from newsrs import system_metrics
from newsrs.alert_history import _valid_row,timestamp
from newsrs.live_alert_history import valid_row as valid_live_row
from newsrs.obs_alert_history import valid_row as valid_obs_row
from newsrs.music_styles import canonical_id
from newsrs.alerts import ThresholdInput

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)

class WorkflowSummary(Strict):
    selected_articles:int=Field(ge=0,le=2**53-1)
    approved_lyrics:int=Field(ge=0,le=2**53-1)
    lyric_documents:int=Field(ge=0,le=2**53-1)
    track_records:int=Field(ge=0,le=2**53-1)
    playlist_entries:int=Field(ge=0,le=2**53-1)
    @model_validator(mode='after')
    def consistent(self):
        if self.approved_lyrics>self.lyric_documents:raise ValueError('Neplatný souhrn textů.')
        return self

class RelatedLyrics(Strict):
    related_lyrics_exist:bool

class ActivityEvent(Strict):
    id:str
    at:str=Field(max_length=40)
    kind:Literal['article','feed_conflict','feed_assignment','lyric','music_job','music_review','playlist','playback']
    subject_id:str|None
    action:str=Field(min_length=1,max_length=80)
    sequence:int|None=Field(ge=0,le=2**53-1)
    title:str|None=Field(max_length=2000)
    _id=field_validator('id')(canonical_id)
    @field_validator('subject_id')
    @classmethod
    def subject(cls,v):return canonical_id(v) if v is not None else None
    @field_validator('at')
    @classmethod
    def stamp(cls,v):
        if timestamp(v)!=v:raise ValueError('Neplatný čas.')
        return v

class ActivityPage(Strict):
    events:list[ActivityEvent]=Field(max_length=100)
    next_cursor:str|None=Field(default=None,max_length=512)
    @model_validator(mode='after')
    def ordered(self):
        keys=[(x.at,x.kind,x.id) for x in self.events]
        if keys!=sorted(keys,reverse=True) or len(set(keys))!=len(keys):raise ValueError('Neplatné pořadí historie.')
        return self

class Memory(Strict):
    total_bytes:int=Field(gt=0,le=2**63-1)
    available_bytes:int=Field(ge=0,le=2**63-1)
    used_estimate_bytes:int=Field(ge=0,le=2**63-1)
    @model_validator(mode='after')
    def check(self):
        if self.available_bytes+self.used_estimate_bytes!=self.total_bytes:raise ValueError('Neplatná paměť.')
        return self
class Cpu(Strict):
    utilization_percent:float|None=Field(ge=0,le=100)
    source:str=Field(min_length=1,max_length=500)
class MemorySample(Strict):
    values:Memory|None
    source:str=Field(min_length=1,max_length=500)
class Device(Strict):
    index:int=Field(ge=0,le=1024)
    name:str=Field(min_length=1,max_length=200)
    utilization_percent:float|None=Field(ge=0,le=100)
    memory_used_bytes:int|None=Field(ge=0,le=2**63-1)
    memory_total_bytes:int|None=Field(gt=0,le=2**63-1)
    temperature_celsius:float|None=Field(ge=-40,le=150)
class Gpu(Strict):
    devices:list[Device]|None=Field(max_length=32)
    source:str=Field(min_length=1,max_length=500)
    observed_at:str|None=Field(default=None,max_length=64)
    @model_validator(mode='after')
    def unique(self):
        if self.devices is not None and len({d.index for d in self.devices})!=len(self.devices):raise ValueError('Duplicitní GPU.')
        return self
class Interface(Strict):
    # Windows appends an interface index to aliases of up to 160 characters.
    interface:str=Field(min_length=1,max_length=200)
    receive_bytes_per_second:int|None=Field(ge=0,le=2**63-1)
    send_bytes_per_second:int|None=Field(ge=0,le=2**63-1)
class Network(Strict):
    interfaces:list[Interface]|None=Field(max_length=32)
    truncated:bool
    source:str=Field(min_length=1,max_length=500)
    @model_validator(mode='after')
    def unique(self):
        if self.interfaces is not None and len({i.interface for i in self.interfaces})!=len(self.interfaces):raise ValueError('Duplicitní rozhraní.')
        return self
class Sensor(Strict):
    sensor:str=Field(min_length=1,max_length=128)
    temperature_celsius:float=Field(ge=-40,le=150)
class Thermal(Strict):
    sensors:list[Sensor]|None=Field(max_length=64)
    truncated:bool
    source:str=Field(min_length=1,max_length=500)
class SystemSample(Strict):
    observed_at:str=Field(min_length=1,max_length=64)
    sample_seconds:float=Field(gt=0,le=30)
    cpu:Cpu
    memory:MemorySample
    gpu:Gpu
    network:Network
    thermal:Thermal
class SystemView(Strict):
    state:Literal['observed','unknown']
    reason:Literal['unavailable','stale','invalid_response']|None
    gpu_state:Literal['available','unavailable','stale']|None
    sample:SystemSample|None
    @model_validator(mode='after')
    def check(self):
        if self.state=='observed' and (self.sample is None or self.reason is not None or self.gpu_state is None):raise ValueError('Neplatný stav systému.')
        if self.state=='unknown' and (self.sample is not None or self.reason is None or self.gpu_state is not None):raise ValueError('Neplatný stav systému.')
        if self.sample and self.gpu_state in ('unavailable','stale') and self.sample.gpu.devices is not None:raise ValueError('Neplatný stav GPU.')
        if self.sample and self.gpu_state=='available' and self.sample.gpu.devices is None:raise ValueError('Neplatný stav GPU.')
        return self

def _age(value,now):
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    if parsed.tzinfo is None or parsed.utcoffset() is None:raise ValueError
    return (now-parsed).total_seconds()

def fresh_system(result:SystemView,now:datetime|None=None)->SystemView:
    if result.state=='unknown':return result
    now=now or datetime.now(timezone.utc)
    try:
        if not -2<=_age(result.sample.observed_at,now)<=15:return SystemView(state='unknown',reason='stale',gpu_state=None,sample=None)
    except (ValueError,TypeError,AttributeError,OverflowError):return SystemView(state='unknown',reason='invalid_response',gpu_state=None,sample=None)
    try:
        observed=result.sample.gpu.observed_at or result.sample.observed_at
        limit=12 if result.sample.gpu.observed_at else 15
        if not -2<=_age(observed,now)<=limit:
            gpu=result.sample.gpu.model_copy(update={'devices':None})
            return result.model_copy(update={'gpu_state':'stale','sample':result.sample.model_copy(update={'gpu':gpu})})
        return result
    except (ValueError,TypeError,AttributeError,OverflowError):
        gpu=result.sample.gpu.model_copy(update={'devices':None})
        return result.model_copy(update={'gpu_state':'unavailable','sample':result.sample.model_copy(update={'gpu':gpu})})

def system_status()->SystemView:
    try:
        sample=SystemSample.model_validate(system_metrics.collector.get())
        gpu_state='unavailable' if sample.gpu.devices is None else 'available'
        return fresh_system(SystemView(state='observed',reason=None,gpu_state=gpu_state,sample=sample))
    except Exception:
        return SystemView(state='unknown',reason='unavailable',gpu_state=None,sample=None)

class AlertIssue(Strict):
    key:Literal['disk','feeds','jobs','gpu_temperature']
    severity:Literal['warning','critical']
    count:int=Field(ge=1,le=2**53-1)
    available_bytes:int|None=Field(default=None,ge=0,le=2**63-1)
    highest_celsius:float|None=Field(default=None,ge=-40,le=150)
    @model_validator(mode='after')
    def check(self):
        if (self.available_bytes is not None)!=(self.key=='disk') or (self.highest_celsius is not None)!=(self.key=='gpu_temperature'):raise ValueError('Neplatné upozornění.')
        return self
class Checks(Strict):
    feeds:Literal['available']
    jobs:Literal['available']
    disk:Literal['available','unknown']
    obs:Literal['not_monitored']
    gpu:Literal['available','partial','unknown']
class AlertSnapshot(Strict):
    observed_at:str=Field(min_length=1,max_length=64)
    issues:list[AlertIssue]=Field(max_length=4)
    thresholds:ThresholdInput
    checks:Checks
    gpu_observed_at:str|None=Field(max_length=64)
    @model_validator(mode='after')
    def check(self):
        _age(self.observed_at,datetime.now(timezone.utc))
        if self.gpu_observed_at is not None:_age(self.gpu_observed_at,datetime.now(timezone.utc))
        if len({i.key for i in self.issues})!=len(self.issues):raise ValueError('Duplicitní upozornění.')
        if any(i.key=='disk' and self.checks.disk!='available' or i.key=='gpu_temperature' and self.checks.gpu=='unknown' for i in self.issues):
            raise ValueError('Upozornění neodpovídá pokrytí měření.')
        return self
class AlertEvent(Strict):
    id:int=Field(ge=1,le=2**53-1)
    key:Literal['disk','feeds','jobs','gpu_temperature']
    state:Literal['normal','warning','critical','unknown']
    coverage:Literal['available','partial','unknown']
    observed_at:str
    @model_validator(mode='after')
    def check(self):_valid_row(self.model_dump());return self
class AlertHistory(Strict):
    events:list[AlertEvent]=Field(max_length=100)
    last_observed_at:str|None
    next_before:int|None=Field(ge=1,le=2**53-1)
    @field_validator('last_observed_at')
    @classmethod
    def stamp(cls,v):
        if v is not None and timestamp(v)!=v:raise ValueError('Neplatný čas měření.')
        return v
class ObsAlertEvent(Strict):
    id:int=Field(ge=1,le=2**53-1)
    state:Literal['disabled','starting','active','inactive','inactive_after_active','reconnecting','unavailable']
    observed_at:str
    @model_validator(mode='after')
    def check(self):valid_obs_row(self.model_dump(),event=True);return self
class ObsAlertHistory(Strict):
    enabled:bool
    revision:int=Field(ge=0,le=2147483647)
    state:Literal['disabled','starting','active','inactive','inactive_after_active','reconnecting','unavailable']
    last_attempt_at:str|None
    last_success_at:str|None
    broker_configured:bool
    events:list[ObsAlertEvent]=Field(max_length=100)
    next_before:int|None=Field(ge=1,le=2**53-1)
    @model_validator(mode='after')
    def check(self):
        if (self.state=='disabled')==self.enabled:raise ValueError('Neplatný stav sledování OBS.')
        for v in (self.last_attempt_at,self.last_success_at):
            if v is not None and timestamp(v)!=v:raise ValueError('Neplatný čas sledování.')
        if self.last_success_at and (not self.last_attempt_at or self.last_success_at>self.last_attempt_at):raise ValueError('Neplatný čas sledování.')
        return self
class LiveAlertEvent(Strict):
    id:int=Field(ge=1,le=2**53-1)
    key:Literal['audio','effect']
    state:str=Field(min_length=1,max_length=40)
    observed_at:str
    @model_validator(mode='after')
    def check(self):valid_live_row(self.model_dump(),event=True);return self
class LiveAlertHistory(Strict):
    events:list[LiveAlertEvent]=Field(max_length=100)
    last_observed_at:str|None
    next_before:int|None=Field(ge=1,le=2**53-1)
    @field_validator('last_observed_at')
    @classmethod
    def stamp(cls,v):
        if v is not None and timestamp(v)!=v:raise ValueError('Neplatný čas měření.')
        return v
