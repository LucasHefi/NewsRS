"""Local review and one-shot dispatch for managed model removal."""
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_model_removal as control, agent_model_removal_context
from newsrs.agent_local_m3u import ui_port
from newsrs.feeds import session_for_request
from newsrs.models_api import ModelId, RemoveModel, _remove_model
from newsrs.music_styles import canonical_id
from newsrs.obs_hls_runtime import local_only

router = APIRouter(prefix='/api/v1/agent-model-removal', tags=['agent-model-removal'])
Status = Literal['pending','approved','running','executing','completed','uncertain','expired','rejected']


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    mode: Literal['review','direct']
    expected_revision: int = Field(ge=0,lt=2147483647)


class Execution(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)
    request_id: str
    _id = field_validator('request_id')(canonical_id)


@router.get('/context/{model}',response_model=agent_model_removal_context.Context)
def read_context(model: ModelId, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return agent_model_removal_context.snapshot(model, session)


@router.get('/settings')
def settings(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return control.policy(session)


@router.put('/settings')
def set_settings(data: PolicyInput, session: Session = Depends(session_for_request)):
    return control.set_policy(data.mode,data.expected_revision,session)


@router.get('/requests', response_model=list[control.Review])
def list_requests(response: Response, status: Status = 'pending', limit: int = Query(default=100,ge=1,le=100),
                  session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; session.execute(text('BEGIN IMMEDIATE')); control.expire(session)
    rows = session.execute(text('SELECT * FROM agent_model_removal_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),
                           {'status':status,'limit':limit}).mappings()
    result = [control._view(row) for row in rows]; session.commit(); return result


@router.get('/requests/{identifier}',response_model=control.Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return control.lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=control.Review)
def accept(identifier: str, session: Session = Depends(session_for_request)):
    return control.accept(identifier,session)


@router.post('/requests/{identifier}/reject',response_model=control.Review)
def reject(identifier: str, session: Session = Depends(session_for_request)):
    return control.reject(identifier,session)


@router.post('/requests/{identifier}/dispatch',response_model=control.Review)
def dispatch(identifier: str, request: Request, response: Response, session: Session = Depends(session_for_request)):
    local_only(request); response.headers['Cache-Control'] = 'private, no-store'
    review,dataset = control.take(identifier,session)
    if dataset is None: return review
    try:
        result = _remove_model(RemoveModel(confirm=True,model=review.proposal.model,expected_identity=review.proposal.expected_identity),
                               session,expected_dataset_tag=dataset,deadline=review.started_at+control.UNCERTAIN,
                               agent_request_id=review.proposal.request_id,expected_policy_revision=review.policy_revision)
        removed = result['removed_bytes'] if result.get('model') == review.proposal.model else None
    except Exception:
        # The side effect could have happened before a failed response or commit.
        session.rollback(); removed = None
    return control.finish(identifier,removed,session)


def execute(data: Execution, session: Session) -> control.Review:
    receipt,claimed = control.claim(data.request_id,session)
    if not claimed: return receipt
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,
                          timeout=httpx.Timeout(50,connect=2)) as client:
            with client.stream('POST',f'/api/v1/agent-model-removal/requests/{data.request_id}/dispatch',
                               headers={'Accept-Encoding':'identity'}): pass
    except (httpx.HTTPError,ValueError,OSError): pass
    return control.lookup(data.request_id,session)
