"""Read-only metadata for a future reviewed local engine import.

This observation does not validate content hashes or copy files.
"""
import hashlib
import os
import sys
import time
from typing import Literal

from pydantic import BaseModel,ConfigDict,Field,model_validator

from newsrs import engine_install,music_runtime
from newsrs.model_catalog import ENGINE_REVISION


class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    revision:str
    source:Literal['ready','missing','busy','unavailable','unsupported']
    source_identity:str|None=Field(pattern=r'^[0-9a-f]{64}$')
    source_bytes:int|None=Field(ge=1,le=2**53-1)
    target:Literal['absent','present','unsafe','unsupported']
    observed_at:float=Field(ge=0,allow_inf_nan=False)
    @model_validator(mode='after')
    def coherent(self):
        if self.revision!=ENGINE_REVISION:raise ValueError('Neplatná revize enginu.')
        if (self.source=='ready')!=(self.source_identity is not None and self.source_bytes is not None):raise ValueError('Neúplný zdroj.')
        if self.source!='ready' and (self.source_identity is not None or self.source_bytes is not None):raise ValueError('Neplatný zdroj.')
        return self


def identity(handles) -> tuple[str,int]:
    if set(handles)!=set(engine_install.FILES):raise ValueError('Neúplný zdroj.')
    digest=hashlib.sha256();total=0
    for name in engine_install.FILES:
        info=os.fstat(handles[name]);total+=info.st_size
        values=(name,*engine_install._signature(info),music_runtime.LOCAL_HASHES[name])
        digest.update(('\0'.join(map(str,values))+'\n').encode('utf-8'))
    if not 1<=total<=2**53-1:raise ValueError('Neplatná velikost.')
    return digest.hexdigest(),total


def snapshot() -> Context:
    target,_=music_runtime.managed_engine_state()
    if not sys.platform.startswith('linux'):
        return Context(revision=ENGINE_REVISION,source='unsupported',source_identity=None,source_bytes=None,target='unsupported',observed_at=time.time())
    if not engine_install._lock.acquire(blocking=False):
        return Context(revision=ENGINE_REVISION,source='busy',source_identity=None,source_bytes=None,target=target,observed_at=time.time())
    first={};second={}
    try:
        try:first=engine_install._open_sources()
        except FileNotFoundError:return Context(revision=ENGINE_REVISION,source='missing',source_identity=None,source_bytes=None,target=target,observed_at=time.time())
        initial=identity(first)
        second=engine_install._open_sources();final=identity(second)
        if initial!=final or initial!=identity(first):raise ValueError('Zdroj se změnil.')
        return Context(revision=ENGINE_REVISION,source='ready',source_identity=initial[0],source_bytes=initial[1],target=target,observed_at=time.time())
    except (OSError,ValueError,engine_install.EngineInstallError):
        return Context(revision=ENGINE_REVISION,source='unavailable',source_identity=None,source_bytes=None,target=target,observed_at=time.time())
    finally:
        for fd in (*first.values(),*second.values()):os.close(fd)
        engine_install._lock.release()
