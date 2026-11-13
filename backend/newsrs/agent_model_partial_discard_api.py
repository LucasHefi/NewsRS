"""Local review and guarded discard of partial model files."""
from typing import Literal
import time

import httpx
from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field,TypeAdapter
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_model_partial_discard as journal,agent_model_partials_context as partials
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port
from newsrs.feeds import session_for_request
from newsrs.models_api import ModelId
from newsrs.obs_hls_runtime import local_only

router=APIRouter(prefix='/api/v1/agent-model-partial-discard',tags=['agent-model-partial-discard'])


class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)


class ContextInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$')
    model:ModelId


class DispatchInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    nonce:str=Field(pattern=r'^[0-9a-f]{64}$')


def same_files(left:partials.Context,right:partials.Context) -> bool:
    return left.state=='available' and right.state=='available' and left.model==right.model and left.files==right.files


@router.get('/context/{model}',response_model=partials.Context)
def local_context(model:ModelId,response:Response):
    response.headers['Cache-Control']='private, no-store';return partials.snapshot(model)


@router.post('/context-bridge',response_model=partials.Context)
def bridge_context(data:ContextInput,request:Request,response:Response):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Datová sada se změnila.')
    result=partials.snapshot(data.model)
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
    rows=session.execute(text('SELECT * FROM agent_model_partial_discard_requests WHERE status=:status ORDER BY created_at,id LIMIT :limit'),{'status':status,'limit':limit}).mappings()
    result=[journal._view(row) for row in rows];session.commit();return result


@router.get('/requests/{identifier}',response_model=journal.Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return journal.lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=journal.Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    review=journal.lookup(identifier,session);expected=review.proposal.context
    if not same_files(expected,partials.snapshot(expected.model)):raise HTTPException(409,'Rozpracované soubory se změnily.')
    return journal.decide(identifier,True,session)


@router.post('/requests/{identifier}/reject',response_model=journal.Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    return journal.decide(identifier,False,session)


@router.post('/requests/{identifier}/dispatch',response_model=journal.Review)
def dispatch(identifier:str,data:DispatchInput,request:Request,response:Response,session:Session=Depends(session_for_request)):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    review,claimed=journal.take(identifier,data.nonce,session)
    if not claimed:return review
    try:
        session.execute(text('BEGIN IMMEDIATE'));row=journal._row(session,identifier)
        if (row is None or row['status']!='applying' or row['dataset_tag']!=_dataset_tag()
                or row['policy_revision']!=journal.policy(session)['revision']):removed=None
        else:removed=partials.discard_if_current(review.proposal.context,deadline=review.started_at+journal.UNCERTAIN)
        session.commit()
    except Exception:
        # Files may already have been unlinked; never retry automatically.
        session.rollback();removed=None
    return journal.finish(identifier,removed,session)


def context(model:ModelId) -> partials.Context:
    tag=_dataset_tag()
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(5,connect=2)) as client:
            with client.stream('POST','/api/v1/agent-model-partial-discard/context-bridge',json={'dataset_tag':tag,'model':model},headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity'
                        or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json'):raise ValueError
                raw=bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw)>8192:raise ValueError
        result=TypeAdapter(partials.Context).validate_json(bytes(raw))
        if _dataset_tag()!=tag or result.model!=model or not 0<=time.time()-result.observed_at<=9:raise ValueError
        return result
    except (httpx.HTTPError,httpx.StreamError,ValueError,TypeError,UnicodeError,OSError):
        raise HTTPException(503,'Stav rozpracovaných souborů nelze ověřit.') from None


def execute(identifier:str,session:Session) -> journal.Review:
    existing=journal.lookup(identifier,session)
    if existing.status!='approved':return existing
    if not same_files(existing.proposal.context,context(existing.proposal.context.model)):
        raise HTTPException(409,'Rozpracované soubory se změnily.')
    receipt,nonce=journal.claim(identifier,session)
    if nonce is None:return receipt
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(30,connect=2)) as client:
            with client.stream('POST',f'/api/v1/agent-model-partial-discard/requests/{identifier}/dispatch',json={'nonce':nonce},headers={'Accept-Encoding':'identity'}):pass
    except (httpx.HTTPError,httpx.StreamError,ValueError,OSError):pass
    return journal.lookup(identifier,session)
