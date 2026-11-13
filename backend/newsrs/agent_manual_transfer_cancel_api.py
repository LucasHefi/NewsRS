"""Local review and one-shot dispatch of manual transfer cancellation."""
from typing import Literal

import httpx
from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field,TypeAdapter
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_manual_model_transfer as manager,agent_manual_transfer_cancel as journal
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port
from newsrs.feeds import session_for_request
from newsrs.obs_hls_runtime import local_only

router=APIRouter(prefix='/api/v1/agent-manual-transfer-cancel',tags=['agent-manual-transfer-cancel'])


class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)


class ContextInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$')


class DispatchInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    nonce:str=Field(pattern=r'^[0-9a-f]{64}$')


@router.get('/context',response_model=manager.Context)
def local_context(response:Response):
    response.headers['Cache-Control']='private, no-store';return manager.snapshot()


@router.post('/context-bridge',response_model=manager.Context)
def bridge_context(data:ContextInput,request:Request,response:Response):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Datová sada se změnila.')
    result=manager.snapshot()
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Datová sada se změnila.')
    return result


@router.get('/settings')
def settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.policy(session)


@router.put('/settings')
def update_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    return journal.set_policy(data.mode,data.expected_revision,session)


@router.get('/requests',response_model=list[journal.Review])
def requests(response:Response,status:Literal['pending','approved']='pending',limit:int=Query(default=100,ge=1,le=100),
             session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));journal.expire(session)
    rows=session.execute(text('SELECT * FROM agent_manual_transfer_cancel_requests WHERE status=:status ORDER BY created_at,id LIMIT :limit'),{'status':status,'limit':limit}).mappings()
    result=[journal._view(row) for row in rows];session.commit();return result


@router.get('/requests/{identifier}',response_model=journal.Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return journal.lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=journal.Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    review=journal.lookup(identifier,session);current=manager.snapshot();proposal=review.proposal
    if (current.state!='running' or (current.transfer_id,current.operation,current.model)!=(proposal.transfer_id,proposal.operation,proposal.model)):
        raise HTTPException(409,'Přenos se změnil.')
    return journal.decide(identifier,True,session)


@router.post('/requests/{identifier}/reject',response_model=journal.Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    return journal.decide(identifier,False,session)


@router.post('/requests/{identifier}/dispatch',response_model=journal.Review)
def dispatch(identifier:str,data:DispatchInput,request:Request,response:Response,session:Session=Depends(session_for_request)):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    review,claimed=journal.take(identifier,data.nonce,session)
    if not claimed:return review
    proposal=review.proposal
    try:
        # Hold the policy write lock until the guarded signal is issued. A
        # delayed manager lock must not allow a signal after the deadline.
        session.execute(text('BEGIN IMMEDIATE'));row=journal._row(session,identifier)
        if (row is None or row['status']!='applying' or row['dataset_tag']!=_dataset_tag()
                or row['policy_revision']!=journal.policy(session)['revision']):outcome=None
        else:outcome=manager.cancel_if_current(proposal.transfer_id,proposal.operation,proposal.model,deadline=review.started_at+journal.UNCERTAIN)
        session.commit()
    except Exception:
        session.rollback();outcome=None
    return journal.finish(identifier,outcome,session)


def context() -> manager.Context:
    tag=_dataset_tag()
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(5,connect=2)) as client:
            with client.stream('POST','/api/v1/agent-manual-transfer-cancel/context-bridge',json={'dataset_tag':tag},headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity'
                        or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json'):raise ValueError
                raw=bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw)>4096:raise ValueError
        import time
        result=TypeAdapter(manager.Context).validate_json(bytes(raw))
        if _dataset_tag()!=tag or not 0<=time.time()-result.observed_at<=9:raise ValueError
        return result
    except (httpx.HTTPError,httpx.StreamError,ValueError,TypeError,UnicodeError,OSError):
        raise HTTPException(503,'Stav přenosu nelze ověřit.') from None


def execute(identifier:str,session:Session) -> journal.Review:
    existing=journal.lookup(identifier,session)
    if existing.status!='approved':return existing
    current=context();proposal=existing.proposal
    if (current.state!='running' or (current.transfer_id,current.operation,current.model)!=(proposal.transfer_id,proposal.operation,proposal.model)):
        raise HTTPException(409,'Přenos se změnil nebo již neběží.')
    receipt,nonce=journal.claim(identifier,session)
    if nonce is None:return receipt
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(15,connect=2)) as client:
            with client.stream('POST',f'/api/v1/agent-manual-transfer-cancel/requests/{identifier}/dispatch',
                               json={'nonce':nonce},headers={'Accept-Encoding':'identity'}):pass
    except (httpx.HTTPError,httpx.StreamError,ValueError,OSError):pass
    return journal.lookup(identifier,session)
