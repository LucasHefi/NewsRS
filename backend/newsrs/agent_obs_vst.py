"""Read-only OBS VST2 inventory; no source settings or credentials leave the service."""
from datetime import datetime, timezone
import os
from typing import Literal
from uuid import UUID
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator, model_validator
from newsrs import obs_vst
from newsrs.obs_status import CheckInput, ObsProblem


def name(value):
    if not isinstance(value,str) or not 1<=len(value)<=500 or any(ord(c)==0 or 0xD800<=ord(c)<=0xDFFF for c in value):
        raise ValueError('Invalid name')
    return value


def identifier(value):
    if str(UUID(value))!=value: raise ValueError('Invalid identifier')
    return value


class InspectInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    source_name: str
    source_uuid: str
    _name=field_validator('source_name')(name)
    _id=field_validator('source_uuid')(identifier)


class Source(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    source_name:str
    source_uuid:str
    input_kind:str
    _names=field_validator('source_name','input_kind')(name)
    _id=field_validator('source_uuid')(identifier)


class Filter(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:str
    enabled:bool
    index:int=Field(ge=0,le=10000)
    plugin:str|None
    settings_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    _name=field_validator('name')(name)
    @field_validator('plugin')
    @classmethod
    def plugin_basename(cls,value):
        if value is not None:
            name(value)
            if '/' in value or '\\' in value: raise ValueError('Invalid plugin basename')
        return value


class Observed(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    observed_at:str=Field(min_length=1,max_length=64)
    @field_validator('observed_at')
    @classmethod
    def timestamp(cls,value):
        if datetime.fromisoformat(value.replace('Z','+00:00')).utcoffset() is None: raise ValueError('Invalid timestamp')
        return value


class Sources(Observed):
    sources:list[Source]=Field(max_length=500)
    truncated:bool
    @model_validator(mode='after')
    def unique(self):
        if len({s.source_name for s in self.sources})!=len(self.sources) or len({s.source_uuid for s in self.sources})!=len(self.sources): raise ValueError('Duplicate source')
        return self


class Inspection(Observed,Source):
    outcome:Literal['inspected']
    stream_active:bool
    recording_active:bool
    filters:list[Filter]=Field(max_length=100)
    @model_validator(mode='after')
    def unique(self):
        if len({item.name for item in self.filters})!=len(self.filters): raise ValueError('Duplicate filter')
        return self


def require_fresh(value):
    observed=datetime.fromisoformat(value.observed_at.replace('Z','+00:00'))
    if not -5<=(datetime.now(timezone.utc)-observed).total_seconds()<=30: raise ValueError('Observation is stale')
    return value


def connection():
    raw=os.environ.get('NEWSRS_AGENT_OBS_VST_PORT','');password=os.environ.get('NEWSRS_AGENT_OBS_VST_PASSWORD','')
    try:
        if not raw.isascii() or not raw.isdecimal() or len(raw)>5: raise ValueError
        return CheckInput(port=int(raw),password=SecretStr(password))
    except (ValueError,ValidationError): raise HTTPException(503,'Připojení OBS pro čtení efektů není nastavené.') from None


async def read(data:InspectInput|None):
    config=connection()
    if not obs_vst._lock.acquire(blocking=False): raise HTTPException(409,'Jiné čtení efektů právě probíhá.')
    try:
        try:
            request=config if data is None else obs_vst.InspectInput(port=config.port,password=config.password,source_name=data.source_name,expected_source_uuid=data.source_uuid)
            raw=await obs_vst.exchange(request,False,list_sources=data is None)
            after=connection()
            if (config.port,config.password.get_secret_value())!=(after.port,after.password.get_secret_value()): raise HTTPException(409,'Připojení OBS se během čtení změnilo.')
            raw['observed_at']=datetime.now(timezone.utc).isoformat()
            return require_fresh(Sources.model_validate(raw) if data is None else Inspection.model_validate(raw))
        except ObsProblem as exc:
            if exc.code=='source_changed': raise HTTPException(409,'Zdroj OBS se mezitím změnil.') from None
            raise HTTPException(502,'Stav efektů OBS nelze bezpečně načíst.') from None
        except (TypeError,ValueError,OverflowError): raise HTTPException(502,'Odpověď OBS nelze ověřit.') from None
    finally: obs_vst._lock.release()
