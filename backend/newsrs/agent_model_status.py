"""Bounded observations of installed music runtimes and their model cards."""
import math,time
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field,model_validator
from fastapi import Response
from newsrs import music_api,model_catalog,acestep_catalog
from newsrs.models import MusicModelPreference

class WorkerObservation(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['unknown','offline','stale','recent']
    phase:Literal['waiting','working','error']|None
    age_seconds:int|None=Field(ge=0,le=15)
    @model_validator(mode='after')
    def coherent(self):
        if self.state=='recent':
            if self.phase is None or self.age_seconds is None:raise ValueError('Invalid worker observation')
        elif self.phase is not None or self.age_seconds is not None:raise ValueError('Unexpected worker observation')
        return self
class Variant(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    model:Literal['yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k']
    variant:Literal['Q8_0','Q5_K_M','Q6_K']
    detected:bool
    size_bytes:int=Field(ge=1,le=2**53-1)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)
class Ace(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    model:Literal['acestep-v15-turbo']
    detected:bool
    external_verifier_required:bool
    license_acknowledged:bool
    model_url:str=Field(min_length=1,max_length=1000)
    license_url:str=Field(min_length=1,max_length=1000)
    repository:str=Field(min_length=1,max_length=200)
    revision:str=Field(min_length=1,max_length=200)
class RuntimeStatus(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    observed_at:float=Field(ge=0,allow_inf_nan=False)
    detected:bool
    engine_location:Literal['newsrs','local_studio']|None
    running_in_flatpak:bool
    generation_available:bool
    selected_source:Literal['local_studio','managed']|None
    preference_revision:int|None=Field(ge=0,le=2**53-1)
    worker_mode:Literal['local','external']
    external_worker:WorkerObservation|None
    license_acknowledged:bool
    license_id:str=Field(min_length=1,max_length=100)
    license_url:str=Field(min_length=1,max_length=1000)
    repository:str=Field(min_length=1,max_length=200)
    repository_revision:str=Field(min_length=1,max_length=200)
    model_url:str=Field(min_length=1,max_length=1000)
    variants:list[Variant]=Field(min_length=3,max_length=3)
    acestep:Ace
    @model_validator(mode='after')
    def coherent(self):
        if self.detected!=(self.engine_location is not None):raise ValueError('Invalid engine state')
        if (self.selected_source is None)!=(self.preference_revision is None):raise ValueError('Invalid preference')
        if (self.external_worker is not None)!=(self.worker_mode=='external'):raise ValueError('Invalid worker mode')
        expected={'yue2-3b-q8_0':'Q8_0','yue2-3b-q5_k_m':'Q5_K_M','yue2-3b-q6_k':'Q6_K'}
        if len({v.model for v in self.variants})!=3 or any(expected[v.model]!=v.variant for v in self.variants):raise ValueError('Invalid variants')
        if any((v.size_bytes,v.sha256)!=(model_catalog.MODEL_IDS[v.model].size,model_catalog.MODEL_IDS[v.model].sha256) for v in self.variants):raise ValueError('Invalid model metadata')
        if (self.license_id,self.license_url,self.repository,self.repository_revision,self.model_url)!=('CC BY-NC 4.0',model_catalog.LICENSE_URL,model_catalog.REPOSITORY,model_catalog.REVISION,model_catalog.MODEL_URL):raise ValueError('Invalid catalog identity')
        if (self.acestep.repository,self.acestep.revision,self.acestep.model_url,self.acestep.license_url)!=(acestep_catalog.REPOSITORY,acestep_catalog.REVISION,acestep_catalog.MODEL_URL,acestep_catalog.LICENSE_URL):raise ValueError('Invalid model card identity')
        return self

def snapshot(session):
    data=music_api.runtime_status(Response(),session)
    preference=session.get(MusicModelPreference,'main')
    variants=[]
    for item in data['variants']:
        metadata=model_catalog.MODEL_IDS[item['model']]
        variants.append({**item,'size_bytes':metadata.size,'sha256':metadata.sha256})
    return RuntimeStatus(observed_at=time.time(),detected=data['detected'],engine_location=data['engine_location'],
        running_in_flatpak=data['running_in_flatpak'],generation_available=data['generation_available'],selected_source=data['source'],preference_revision=preference.revision if preference else None,
        worker_mode=data['worker_mode'],external_worker=data['external_worker'],license_acknowledged=data['license_acknowledged'],
        license_id='CC BY-NC 4.0',license_url=model_catalog.LICENSE_URL,repository=model_catalog.REPOSITORY,
        repository_revision=model_catalog.REVISION,model_url=model_catalog.MODEL_URL,variants=variants,
        acestep={**data['acestep'],'repository':acestep_catalog.REPOSITORY,'revision':acestep_catalog.REVISION})

def fresh(value):
    age=time.time()-value.observed_at
    if not 0<=age<=15:raise ValueError('Stav modelů zastaral.')
    if value.external_worker and value.external_worker.state=='recent':
        # The source rounds age down to whole seconds. Account for that
        # uncertainty so a delayed MCP response never extends the lease.
        elapsed=math.ceil(age)
        if value.external_worker.age_seconds+elapsed>=15:
            value.external_worker=WorkerObservation(state='stale',phase=None,age_seconds=None)
        else:value.external_worker.age_seconds+=elapsed
    return value
