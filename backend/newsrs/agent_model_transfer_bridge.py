"""Scoped transport to the matching local model-transfer manager."""
import httpx
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,TypeAdapter,model_validator
from typing import Literal
from newsrs import agent_model_transfer_journal as journal,model_catalog
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port

class Variant(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    model:journal.Model
    model_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    total_bytes:int=Field(ge=1,le=2**53-1)
    @model_validator(mode='after')
    def coherent(self):
        files=model_catalog.files_for_model(self.model)
        if self.model_sha256!=files[0].sha256 or self.total_bytes!=sum(x.size for x in files):raise ValueError('Invalid metadata')
        return self
class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    policy_revision:int=Field(ge=0,le=2147483647)
    mode:Literal['review','direct']
    license_acknowledged:bool
    repository:str
    repository_revision:str
    variants:list[Variant]=Field(min_length=3,max_length=3)
    @model_validator(mode='after')
    def coherent(self):
        if (self.repository,self.repository_revision)!=(model_catalog.REPOSITORY,model_catalog.REVISION) or (self.policy_revision==0 and self.mode!='review'):raise ValueError('Invalid context')
        if {x.model for x in self.variants}!=set(model_catalog.MODEL_IDS):raise ValueError('Invalid variants')
        return self

def call(operation,identifier=None,proposal=None):
    tag=_dataset_tag();data={'dataset_tag':tag,'operation':operation,'identifier':identifier,'proposal':proposal.model_dump() if proposal is not None else None}
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(30,connect=2)) as client:
            with client.stream('POST','/api/v1/agent-model-transfer/bridge',json=data,headers={'Accept-Encoding':'identity'}) as response:
                if response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity' or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json':raise HTTPException(409,'Místní rozhraní žádost nepotvrdilo; ověřte stav.')
                raw=bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw)>65536:raise HTTPException(409,'Odpověď místního rozhraní není platná.')
        result=TypeAdapter(Context if operation=='context' else journal.Receipt).validate_json(bytes(raw))
        if _dataset_tag()!=tag:raise ValueError('Dataset changed')
        if identifier is not None and result.request_id!=identifier:raise ValueError('Wrong identity')
        if proposal is not None and result.model_dump(include=set(journal.Proposal.model_fields))!=proposal.model_dump():raise ValueError('Wrong proposal')
        return result
    except (httpx.HTTPError,ValueError,OSError):raise HTTPException(503,'Místní rozhraní neodpovědělo; ověřte stav žádosti.') from None
