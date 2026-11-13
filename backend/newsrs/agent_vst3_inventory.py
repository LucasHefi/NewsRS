"""Bounded observation of VST3 availability and managed snapshot cleanup."""
import time
from typing import Literal

import httpx
from fastapi import APIRouter,HTTPException,Request,Response
from pydantic import BaseModel,ConfigDict,Field,TypeAdapter,model_validator

from newsrs import vst3_api,vst3_snapshot_cleanup
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port
from newsrs.obs_video_apply import _local

router=APIRouter(prefix='/api/v1/agent-vst3-inventory',tags=['agent-vst3-inventory'])


class Input(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$')
    kind:Literal['status','snapshots']


class Status(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    available:bool
    observed_at:float=Field(ge=0,allow_inf_nan=False)


class Item(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:str=Field(pattern=r'^newsrs-vst3-snapshot-[a-z0-9_]{8}$')
    state:Literal['ready','manual']
    token:str|None=Field(pattern=r'^[a-f0-9]{32}$')
    size_bytes:int|None=Field(ge=0,le=512*1024**2+4096)
    @model_validator(mode='after')
    def coherent(self):
        if self.state=='ready' and (self.token is None or self.size_bytes is None):raise ValueError('Neúplný snapshot.')
        if self.state=='manual' and (self.token is not None or self.size_bytes is not None):raise ValueError('Neplatný snapshot.')
        return self


class Page(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    supported:bool
    busy:bool
    truncated:bool
    items:list[Item]=Field(max_length=50)
    observed_at:float=Field(ge=0,allow_inf_nan=False)
    @model_validator(mode='after')
    def coherent(self):
        names=[item.name for item in self.items]
        if names!=sorted(set(names)):raise ValueError('Neplatné pořadí.')
        if (not self.supported or self.busy) and (self.items or self.truncated):raise ValueError('Neplatný stav.')
        if not self.supported and self.busy:raise ValueError('Neplatný stav.')
        return self


@router.post('/bridge')
def bridge(data:Input,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Datová sada se změnila.')
    try:
        value=Status(available=vst3_api._available(),observed_at=time.time()) if data.kind=='status' else Page(**vst3_snapshot_cleanup.list_snapshots(),observed_at=time.time())
    except (OSError,ValueError,TypeError):raise HTTPException(503,'Stav VST3 nelze bezpečně ověřit.') from None
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Datová sada se změnila.')
    return value


def call(kind:Literal['status','snapshots']) -> Status|Page:
    tag=_dataset_tag();model=Status if kind=='status' else Page
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(10,connect=2)) as client:
            with client.stream('POST','/api/v1/agent-vst3-inventory/bridge',json={'dataset_tag':tag,'kind':kind},headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity'
                        or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json'):raise ValueError
                raw=bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw)>32768:raise ValueError
        result=TypeAdapter(model).validate_json(bytes(raw))
        if _dataset_tag()!=tag or not 0<=time.time()-result.observed_at<=15:raise ValueError
        return result
    except (httpx.HTTPError,httpx.StreamError,ValueError,TypeError,UnicodeError,OSError):
        raise HTTPException(503,'Stav VST3 nelze ověřit.') from None
