"""Local, authenticated browser relay for agent session requests."""
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_sessions as journal
from newsrs.feeds import session_for_request
from newsrs.local_access import _COOKIE
from newsrs.obs_hls_runtime import local_only

router = APIRouter(prefix='/api/v1/agent-sessions', tags=['agent-sessions'])


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['review','direct']
    expected_revision: int = Field(ge=0, lt=2147483647)


def _authenticated(request, session):
    local_only(request)
    control = getattr(request.app.state, 'access_control', None)
    token = request.cookies.get(_COOKIE)
    if control is None or not control.authorized(token):
        raise HTTPException(401, 'Přihlášená místní relace není dostupná.')
    try:
        if Path(control.database).resolve(strict=True) != Path(session.get_bind().url.database).resolve(strict=True):
            raise ValueError
    except (OSError, TypeError, ValueError):
        raise HTTPException(409, 'Datová sada přihlášení neodpovídá místnímu rozhraní.') from None
    return control, token


@router.get('/settings')
def settings(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return journal.policy(session)


@router.get('/current', response_model=journal.Snapshot)
def current(request: Request, response: Response, session: Session = Depends(session_for_request)):
    import time
    control, token = _authenticated(request, session)
    snapshot = control.agent_snapshot(token)
    if snapshot is None: raise HTTPException(401, 'Přihlášení vypršelo.')
    response.headers['Cache-Control'] = 'private, no-store'
    return journal.Snapshot(**snapshot, observed_at=time.time())


@router.put('/settings')
def change_settings(data: PolicyInput, request: Request, session: Session = Depends(session_for_request)):
    _authenticated(request, session)
    return journal.set_policy(data.mode, data.expected_revision, session)


@router.get('/requests', response_model=list[journal.Review])
def requests(request: Request, response: Response, status: Literal['pending','approved'] = 'pending',
             limit: int = Query(default=20, ge=1, le=100), session: Session = Depends(session_for_request)):
    _authenticated(request, session); response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN IMMEDIATE')); journal.expire(session)
    rows = session.execute(text('SELECT * FROM agent_session_requests WHERE status=:status ORDER BY created_at,id LIMIT :limit'),
                           {'status':status,'limit':limit}).mappings()
    result = [journal._view(row) for row in rows]; session.commit(); return result


@router.get('/requests/{identifier}', response_model=journal.Review)
def request_detail(identifier: str, request: Request, response: Response, session: Session = Depends(session_for_request)):
    _authenticated(request, session); response.headers['Cache-Control'] = 'private, no-store'
    return journal.lookup(identifier, session)

@router.post('/requests/{identifier}/accept', response_model=journal.Review)
def accept(identifier: str, request: Request, session: Session = Depends(session_for_request)):
    _authenticated(request, session); return journal.decide(identifier, True, session)


@router.post('/requests/{identifier}/reject', response_model=journal.Review)
def reject(identifier: str, request: Request, session: Session = Depends(session_for_request)):
    _authenticated(request, session); return journal.decide(identifier, False, session)


@router.post('/requests/{identifier}/dispatch', response_model=journal.Review)
def dispatch(identifier: str, request: Request, response: Response, session: Session = Depends(session_for_request)):
    control, token = _authenticated(request, session); response.headers['Cache-Control'] = 'private, no-store'
    review, claimed = journal.claim(identifier, session)
    if not claimed: return review
    try:
        return journal.execute_claimed(identifier, token, control, session)
    except Exception:
        # The memory change might have happened even if persisting the result failed.
        session.rollback()
        return journal.lookup(identifier, session)
