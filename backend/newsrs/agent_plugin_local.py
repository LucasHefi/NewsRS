"""Local review and guarded agent bridge for text-plugin management."""
from typing import Literal
from fastapi import APIRouter,HTTPException,Request,Response
from pydantic import BaseModel,ConfigDict,Field
from newsrs import agent_plugin_journal as journal,plugin_registry
from newsrs.agent_hls_status import _dataset_tag
from newsrs.obs_video_apply import _local

router=APIRouter(prefix='/api/v1/agent-plugin-registry',tags=['agent-plugin-registry'])
class Policy(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)
class Bridge(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$')
    operation:Literal['context','inspect','propose','get','execute']
    identifier:str|None=None
    path:str|None=Field(default=None,max_length=4096)
    proposal:journal.Proposal|None=None

def _call(function):
    try:return function()
    except (journal.JournalError,plugin_registry.RegistryError,ValueError,OSError):
        raise HTTPException(409,'Registr pluginů nebo žádost nelze bezpečně ověřit.') from None

@router.get('/context')
def context(request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store';return _call(journal.context)

@router.put('/settings')
def set_policy(data:Policy,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return _call(lambda:journal.set_policy(data.mode,data.expected_revision))

@router.get('/requests',response_model=list[journal.Receipt])
def requests(request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return [item for item in _call(journal.read).requests if item.status in ('pending','approved')]

@router.get('/requests/{identifier}',response_model=journal.Receipt)
def request_detail(identifier:str,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store';return _call(lambda:journal.get(identifier))

@router.post('/requests/{identifier}/accept',response_model=journal.Receipt)
def accept(identifier:str,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store';return _call(lambda:journal.approve(identifier))

@router.post('/requests/{identifier}/reject',response_model=journal.Receipt)
def reject(identifier:str,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store';return _call(lambda:journal.reject(identifier))

@router.post('/bridge')
def bridge(data:Bridge,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    def perform():
        if _dataset_tag()!=data.dataset_tag:raise journal.JournalError('Dataset changed')
        if data.operation=='context' and data.identifier is None and data.path is None and data.proposal is None:result=journal.context()
        elif data.operation=='inspect' and data.identifier is None and data.path is not None and data.proposal is None:result=journal.inspect(data.path)
        elif data.operation=='propose' and data.identifier is None and data.path is None and data.proposal is not None:result=journal.propose(data.proposal)
        elif data.operation=='get' and data.identifier is not None and data.path is None and data.proposal is None:result=journal.get(data.identifier)
        elif data.operation=='execute' and data.identifier is not None and data.path is None and data.proposal is None:result=journal.execute(data.identifier)
        else:raise journal.JournalError('Invalid operation')
        if _dataset_tag()!=data.dataset_tag:raise journal.JournalError('Dataset changed')
        return result
    return _call(perform)
