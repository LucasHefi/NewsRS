"""review and guarded deletion of managed VST3 snapshots."""
from contextlib import contextmanager
from typing import Literal

import httpx
from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_vst3_snapshot_context as snapshot,agent_vst3_snapshot_delete as journal,vst3_snapshot_cleanup as cleanup
from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port
from newsrs.feeds import session_for_request
from newsrs.obs_hls_runtime import local_only

router=APIRouter(prefix='/api/v1/agent-vst3-snapshot-delete',tags=['agent-vst3-snapshot-delete'])


class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)


class DispatchInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    nonce:str=Field(pattern=r'^[0-9a-f]{64}$')


def same_snapshot(left:snapshot.Context,right:snapshot.Context) -> bool:
    return (left.name,left.token,left.identity,left.size_bytes)==(right.name,right.token,right.identity,right.size_bytes)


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
    rows=session.execute(text('SELECT * FROM agent_vst3_snapshot_delete_requests WHERE status=:status ORDER BY created_at,id LIMIT :limit'),{'status':status,'limit':limit}).mappings()
    result=[journal._view(row) for row in rows];session.commit();return result


@router.get('/requests/{identifier}',response_model=journal.Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return journal.lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=journal.Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    review=journal.lookup(identifier,session);expected=review.proposal.context
    if not same_snapshot(expected,snapshot.snapshot(snapshot.SnapshotInput(name=expected.name,token=expected.token))):
        raise HTTPException(409,'Dočasná kopie se změnila.')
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
    def mutation_guard():
        try:
            session.execute(text('BEGIN IMMEDIATE'));row=journal._row(session,identifier)
            if (row is None or row['status']!='applying' or row['dataset_tag']!=_dataset_tag()
                    or row['policy_revision']!=journal.policy(session)['revision']):
                raise cleanup.SnapshotUnsafe()
            yield
            session.commit()
        except BaseException:
            session.rollback();raise
    expected=review.proposal.context
    try:
        cleanup.remove_snapshot(expected.name,expected.token,expected_identity=expected.identity,expected_size_bytes=expected.size_bytes,
                                deadline=review.started_at+journal.UNCERTAIN,mutation_guard=mutation_guard)
        removed=True
    except Exception:
        session.rollback();removed=None
    return journal.finish(identifier,removed,session)


def execute(identifier:str,session:Session) -> journal.Review:
    existing=journal.lookup(identifier,session)
    if existing.status!='approved':return existing
    expected=existing.proposal.context
    if not same_snapshot(expected,snapshot.call(snapshot.SnapshotInput(name=expected.name,token=expected.token))):
        raise HTTPException(409,'Dočasná kopie se změnila.')
    receipt,nonce=journal.claim(identifier,session)
    if nonce is None:return receipt
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(90,connect=2)) as client:
            with client.stream('POST',f'/api/v1/agent-vst3-snapshot-delete/requests/{identifier}/dispatch',json={'nonce':nonce},headers={'Accept-Encoding':'identity'}):pass
    except (httpx.HTTPError,httpx.StreamError,ValueError,OSError):pass
    return journal.lookup(identifier,session)
