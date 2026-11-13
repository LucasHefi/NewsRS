"""Local review and guarded publication of an engine import."""
from contextlib import contextmanager
from typing import Literal
import time

import httpx
from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field,TypeAdapter
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_engine_import as journal,agent_engine_import_context as engine_context,engine_install
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port
from newsrs.feeds import session_for_request
from newsrs.obs_hls_runtime import local_only

router=APIRouter(prefix='/api/v1/agent-engine-import',tags=['agent-engine-import'])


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


def same_source(left:engine_context.Context,right:engine_context.Context) -> bool:
    return (left.source=='ready' and right.source=='ready' and left.target=='absent' and right.target=='absent'
            and (left.revision,left.source_identity,left.source_bytes)==(right.revision,right.source_identity,right.source_bytes))


@router.get('/context',response_model=engine_context.Context)
def local_context(response:Response):
    response.headers['Cache-Control']='private, no-store';return engine_context.snapshot()


@router.post('/context-bridge',response_model=engine_context.Context)
def bridge_context(data:ContextInput,request:Request,response:Response):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Datová sada se změnila.')
    result=engine_context.snapshot()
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
    rows=session.execute(text('SELECT * FROM agent_engine_import_requests WHERE status=:status ORDER BY created_at,id LIMIT :limit'),{'status':status,'limit':limit}).mappings()
    result=[journal._view(row) for row in rows];session.commit();return result


@router.get('/requests/{identifier}',response_model=journal.Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return journal.lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=journal.Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    review=journal.lookup(identifier,session)
    if not same_source(review.proposal.context,engine_context.snapshot()):raise HTTPException(409,'Zdroj nebo cíl enginu se změnil.')
    return journal.decide(identifier,True,session)


@router.post('/requests/{identifier}/reject',response_model=journal.Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    return journal.decide(identifier,False,session)


@router.post('/requests/{identifier}/dispatch',response_model=journal.Review)
def dispatch(identifier:str,data:DispatchInput,request:Request,response:Response,session:Session=Depends(session_for_request)):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    review,claimed=journal.take(identifier,data.nonce,session)
    if not claimed:return review
    @contextmanager
    def publication_guard():
        try:
            session.execute(text('BEGIN IMMEDIATE'));row=journal._row(session,identifier)
            if (row is None or row['status']!='applying' or row['dataset_tag']!=_dataset_tag()
                    or row['policy_revision']!=journal.policy(session)['revision']):
                raise engine_install.EngineInstallError('Žádost nebo pravidlo se změnilo.')
            yield
            session.commit()
        except BaseException:
            session.rollback();raise
    expected=review.proposal.context
    try:
        result=engine_install.import_local_engine(expected_source_identity=expected.source_identity,expected_source_bytes=expected.source_bytes,
                                                  deadline=review.started_at+journal.UNCERTAIN,publish_guard=publication_guard)
        created=True if result.get('created') is True else None
    except Exception:
        session.rollback();created=None
    return journal.finish(identifier,created,session)


def context() -> engine_context.Context:
    tag=_dataset_tag()
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(5,connect=2)) as client:
            with client.stream('POST','/api/v1/agent-engine-import/context-bridge',json={'dataset_tag':tag},headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity'
                        or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json'):raise ValueError
                raw=bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw)>4096:raise ValueError
        result=TypeAdapter(engine_context.Context).validate_json(bytes(raw))
        if _dataset_tag()!=tag or not 0<=time.time()-result.observed_at<=9:raise ValueError
        return result
    except (httpx.HTTPError,httpx.StreamError,ValueError,TypeError,UnicodeError,OSError):
        raise HTTPException(503,'Stav místního enginu nelze ověřit.') from None


def execute(identifier:str,session:Session) -> journal.Review:
    existing=journal.lookup(identifier,session)
    if existing.status!='approved':return existing
    if not same_source(existing.proposal.context,context()):raise HTTPException(409,'Zdroj nebo cíl enginu se změnil.')
    receipt,nonce=journal.claim(identifier,session)
    if nonce is None:return receipt
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(90,connect=2)) as client:
            with client.stream('POST',f'/api/v1/agent-engine-import/requests/{identifier}/dispatch',json={'nonce':nonce},headers={'Accept-Encoding':'identity'}):pass
    except (httpx.HTTPError,httpx.StreamError,ValueError,OSError):pass
    return journal.lookup(identifier,session)
