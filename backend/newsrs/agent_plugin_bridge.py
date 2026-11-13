"""Typed agent bridge to the matching local plugin-management process."""
import httpx
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,TypeAdapter,field_validator,model_validator
from typing import Literal
from newsrs import agent_plugin_journal as journal,plugin_registry
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port

class Entry(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    path:str=Field(max_length=4096)
    plugin_id:str=Field(pattern=r'^[a-z][a-z0-9-]{1,62}$')
    version:str=Field(pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$',max_length=64)
    manifest_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    enabled:bool
    available:bool
    @field_validator('path')
    @classmethod
    def valid_path(cls,value):
        if not plugin_registry._valid_path(value):raise ValueError('Invalid path')
        return value
class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    revision:str|None
    policy_revision:int=Field(ge=0,le=2147483647)
    mode:Literal['review','direct']
    plugins:list[Entry]=Field(max_length=8)
    _revision=field_validator('revision')(journal._optional_id)
    @model_validator(mode='after')
    def coherent(self):
        if self.policy_revision==0 and self.mode!='review':raise ValueError('Invalid policy')
        if len({x.plugin_id for x in self.plugins})!=len(self.plugins):raise ValueError('Duplicate plugin')
        return self
class Inspection(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    plugin_id:str=Field(pattern=r'^[a-z][a-z0-9-]{1,62}$')
    version:str=Field(pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$',max_length=64)
    manifest_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    entrypoint_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    permissions:list[Literal['selected_text']]=Field(min_length=1,max_length=1)

def call(operation,identifier=None,path=None,proposal=None):
    tag=_dataset_tag();data={'dataset_tag':tag,'operation':operation,'identifier':identifier,'path':path,'proposal':proposal.model_dump() if proposal is not None else None}
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(30,connect=2)) as client:
            with client.stream('POST','/api/v1/agent-plugin-registry/bridge',json=data,headers={'Accept-Encoding':'identity'}) as response:
                if response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity' or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json':raise HTTPException(409,'Místní rozhraní žádost nepotvrdilo; ověřte stav.')
                raw=bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw)>65536:raise HTTPException(409,'Odpověď místního rozhraní není platná.')
        model=Context if operation=='context' else Inspection if operation=='inspect' else journal.Receipt
        result=TypeAdapter(model).validate_json(bytes(raw))
        if _dataset_tag()!=tag:raise ValueError('Dataset changed')
        if identifier is not None and result.request_id!=identifier:raise ValueError('Wrong identity')
        if proposal is not None and result.model_dump(include=set(journal.Proposal.model_fields))!=proposal.model_dump():raise ValueError('Wrong proposal')
        return result
    except (httpx.HTTPError,ValueError,OSError):raise HTTPException(503,'Místní rozhraní neodpovědělo; ověřte stav žádosti.') from None
