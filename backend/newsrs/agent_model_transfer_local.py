"""Local review and guarded bridge for model download/import starts."""
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Request,Response
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy.orm import Session
from newsrs import agent_model_transfer_journal as journal
from newsrs.agent_hls_status import _dataset_tag
from newsrs.feeds import session_for_request
from newsrs.obs_video_apply import _local

router=APIRouter(prefix='/api/v1/agent-model-transfer',tags=['agent-model-transfer'])
class Policy(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)
class Bridge(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$')
    operation:Literal['context','propose','get','execute','cancel']
    identifier:str|None=None
    proposal:journal.Proposal|None=None

def _call(function):
    try:return function()
    except (journal.JournalError,ValueError,OSError):raise HTTPException(409,'Přípravu modelu nebo žádost nelze bezpečně ověřit.') from None

@router.get('/context')
def context(request:Request,response:Response,session:Session=Depends(session_for_request)):
    _local(request);response.headers['Cache-Control']='private, no-store';return _call(lambda:journal.context(session))

@router.put('/settings')
def set_policy(data:Policy,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store';return _call(lambda:journal.set_policy(data.mode,data.expected_revision))

@router.get('/requests',response_model=list[journal.Receipt])
def requests(request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    state=_call(journal.read)
    return [_call(lambda identifier=item.request_id:journal.get(identifier)) for item in state.requests if item.status in ('pending','approved','starting','running')]

@router.get('/requests/{identifier}',response_model=journal.Receipt)
def request_detail(identifier:str,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return _call(lambda:journal.get(identifier))

@router.post('/requests/{identifier}/accept',response_model=journal.Receipt)
def accept(identifier:str,request:Request,response:Response,session:Session=Depends(session_for_request)):
    _local(request);response.headers['Cache-Control']='private, no-store';return _call(lambda:journal.approve(identifier,session))

@router.post('/requests/{identifier}/reject',response_model=journal.Receipt)
def reject(identifier:str,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store';return _call(lambda:journal.reject(identifier))

@router.post('/bridge')
def bridge(data:Bridge,request:Request,response:Response,session:Session=Depends(session_for_request)):
    _local(request);response.headers['Cache-Control']='private, no-store'
    def perform():
        if _dataset_tag()!=data.dataset_tag:raise journal.JournalError('Dataset changed')
        if data.operation=='context' and data.identifier is None and data.proposal is None:result=journal.context(session)
        elif data.operation=='propose' and data.identifier is None and data.proposal is not None:result=journal.propose(data.proposal,session)
        elif data.operation=='get' and data.identifier is not None and data.proposal is None:result=journal.get(data.identifier)
        elif data.operation=='execute' and data.identifier is not None and data.proposal is None:result=journal.execute(data.identifier,session)
        elif data.operation=='cancel' and data.identifier is not None and data.proposal is None:result=journal.cancel(data.identifier)
        else:raise journal.JournalError('Invalid operation')
        if _dataset_tag()!=data.dataset_tag:raise journal.JournalError('Dataset changed')
        return result
    return _call(perform)
