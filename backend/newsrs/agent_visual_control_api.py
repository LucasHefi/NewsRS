"""Local review and one-shot dispatch for visual bridge requests.

Router registration and agent-facing authorization are deliberately separate.
"""
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_visual_control as control
from newsrs.agent_local_m3u import ui_port
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id
from newsrs.obs_hls_runtime import local_only
from newsrs.obs_visual_runtime import StartInput, manager

router = APIRouter(prefix='/api/v1/agent-visual-control', tags=['agent-visual-control'])
Status = Literal['pending','approved','running','executing','completed','uncertain','expired','rejected']


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['review','direct']
    expected_revision: int = Field(ge=0, lt=2147483647)


class Execution(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    action: control.Action
    _id = field_validator('request_id')(canonical_id)


@router.get('/settings/{action}')
def read_settings(action: control.Action, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return control.policy(session, action)


@router.put('/settings/{action}')
def write_settings(action: control.Action, data: PolicyInput, session: Session = Depends(session_for_request)):
    return control.set_policy(action, data.mode, data.expected_revision, session)


@router.get('/requests', response_model=list[control.Review])
def list_requests(response: Response, status: Status = 'pending', limit: int = Query(default=100, ge=1, le=100),
                  session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN IMMEDIATE')); control.expire(session)
    rows = session.execute(text('SELECT * FROM agent_visual_control_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),
                           {'status':status, 'limit':limit}).mappings()
    result = [control._view(row) for row in rows]; session.commit(); return result


@router.get('/requests/{identifier}', response_model=control.Review)
def request_detail(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return control.lookup(identifier, session)

@router.post('/requests/{identifier}/accept', response_model=control.Review)
def accept_request(identifier: str, session: Session = Depends(session_for_request)):
    return control.accept(identifier, session)


@router.post('/requests/{identifier}/reject', response_model=control.Review)
def reject_request(identifier: str, session: Session = Depends(session_for_request)):
    return control.reject(identifier, session)


@router.post('/requests/{identifier}/dispatch', response_model=control.Review)
def dispatch_request(identifier: str, request: Request, response: Response, session: Session = Depends(session_for_request)):
    local_only(request); response.headers['Cache-Control'] = 'private, no-store'
    review, dataset = control.take(identifier, session)
    if dataset is None: return review
    proposal = review.proposal
    try:
        start = (StartInput(scene_id=proposal.scene_id, allow_local_clients=proposal.allow_local_clients,
                            allow_current=proposal.allow_current) if proposal.action == 'start' else None)
        raw = manager.agent_apply_if_current(epoch=proposal.epoch, dataset_tag=dataset, action=proposal.action,
            deadline=review.started_at + control.UNCERTAIN, session=session if start else None,
            start=start, expected_scene_revision=proposal.expected_scene_revision)
        expected = 'running' if proposal.action == 'start' else 'stopped'
        result = 'applied' if raw.get('status') == expected else None
    except Exception:
        # A failure may follow a side effect. Never issue the action again.
        result = None
    return control.finish(identifier, result, session)


def execute(data: Execution, session: Session) -> control.Review:
    """Claim once, deliver once to matching UI, and consult durable state."""
    existing = control.lookup(data.request_id, session)
    if existing.proposal.action != data.action: raise HTTPException(409, 'Akce neodpovídá žádosti.')
    receipt, claimed = control.claim(data.request_id, session)
    if not claimed: return receipt
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}', trust_env=False, follow_redirects=False,
                          timeout=httpx.Timeout(50, connect=2)) as client:
            with client.stream('POST', f'/api/v1/agent-visual-control/requests/{data.request_id}/dispatch',
                               headers={'Accept-Encoding':'identity'}):
                pass
    except (httpx.HTTPError, ValueError, OSError):
        pass
    return control.lookup(data.request_id, session)
