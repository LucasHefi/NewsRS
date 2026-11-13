"""User-configured review of agent track decisions; no claim of human identity."""
from datetime import datetime, timezone
import re
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.alert_history import timestamp
from newsrs.agent_tracks import TrackDecisionInput
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id
from newsrs.tracks import DecisionInput, _decide_track, _latest_decision, _track

router = APIRouter(prefix='/api/v1/agent-reviews', tags=['agent-reviews'])
MAX_REVIEWS = 10000
MAX_PENDING = 100


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    track_decisions: Literal['direct','review']
    expected_revision: int = Field(ge=0, lt=2147483647)


class TrackProposal(TrackDecisionInput):
    request_id: str = Field(min_length=36, max_length=36)
    _id = field_validator('request_id')(canonical_id)


class ReviewView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    artifact_id: str
    decision: Literal['approved','rejected','draft']
    expected_sequence: int = Field(ge=0, le=1000000)
    expected_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    policy_revision: int = Field(ge=1, le=2147483647)
    status: Literal['pending','accepted','rejected']
    result_sequence: int | None
    playlist_result: Literal['not_applicable','disabled','already_approved','already_present','full','added'] | None
    created_at: str
    resolved_at: str | None

    _ids = field_validator('id','artifact_id')(canonical_id)

    @model_validator(mode='after')
    def consistent(self):
        if timestamp(self.created_at) != self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at) != self.resolved_at):
            raise ValueError('Neplatný čas žádosti.')
        if self.status in ('pending','rejected'):
            if self.result_sequence is not None or self.playlist_result is not None or (self.resolved_at is None) != (self.status == 'pending'):
                raise ValueError('Neplatný stav žádosti.')
        elif (self.resolved_at is None or self.result_sequence != self.expected_sequence + 1 or self.playlist_result is None or
              ((self.decision == 'approved') == (self.playlist_result == 'not_applicable'))):
            raise ValueError('Neplatný výsledek žádosti.')
        return self


def _now(): return timestamp(datetime.now(timezone.utc).isoformat())


def policy(session):
    row = session.execute(text('SELECT revision,track_decisions FROM agent_review_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0, 'track_decisions':'direct'}


def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_track_reviews WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def view(row):
    return ReviewView.model_validate(dict(row))


def valid_backup_policy(row):
    if row['id'] != 1 or type(row['revision']) is not int or not 1 <= row['revision'] <= 2147483647 or row['track_decisions'] not in ('direct','review'): raise ValueError


def valid_backup_review(row):
    item = view(row)
    for identifier in (item.id, item.artifact_id):
        if str(UUID(identifier)) != identifier: raise ValueError
    if not re.fullmatch(r'[a-f0-9]{64}', item.expected_sha256) or not 0 <= item.expected_sequence <= 1000000 or not 1 <= item.policy_revision <= 2147483647: raise ValueError
    if timestamp(item.created_at) != item.created_at: raise ValueError
    if item.resolved_at is not None and timestamp(item.resolved_at) != item.resolved_at: raise ValueError
    if item.status == 'pending' and (item.resolved_at is not None or item.result_sequence is not None or item.playlist_result is not None): raise ValueError
    if item.status == 'rejected' and (item.resolved_at is None or item.result_sequence is not None or item.playlist_result is not None): raise ValueError
    if item.status == 'accepted' and (item.resolved_at is None or item.result_sequence != item.expected_sequence + 1 or item.playlist_result is None): raise ValueError
    if item.status == 'accepted' and ((item.decision == 'approved') == (item.playlist_result == 'not_applicable')): raise ValueError


def propose(artifact_id: str, data: TrackProposal, session: Session):
    # Recover an existing result before touching audio that may have vanished.
    session.execute(text('BEGIN IMMEDIATE'))
    previous = _row(session, data.request_id)
    if previous:
        if (previous['artifact_id'], previous['decision'], previous['expected_sequence'], previous['expected_sha256']) != (artifact_id, data.decision, data.expected_sequence, data.expected_sha256):
            raise HTTPException(409, 'Identifikátor již patří jinému požadavku.')
        result = view(previous); session.commit(); return result
    session.rollback()
    _decide_track(artifact_id, DecisionInput(decision=data.decision, expected_sequence=data.expected_sequence), session,
                  agent=True, expected_sha256=data.expected_sha256, review_id=data.request_id, submit_request=True)
    return view(_row(session, data.request_id))


def require_track_execution(session, artifact_id, decision, sequence, sha, review_id, submit_request=False):
    """Called while the track decision owns its SQLite write transaction."""
    setting = policy(session)
    if review_id is None:
        if setting['track_decisions'] != 'direct': raise HTTPException(409, 'Rozhodnutí vyžaduje uživatelskou kontrolu; vytvořte žádost.')
        return None
    item = _row(session, review_id)
    if item is None:
        if not submit_request: raise HTTPException(404, 'Žádost nebyla nalezena.')
        # Persist the implicit default before recording its policy revision.
        if setting['revision'] == 0:
            session.execute(text("INSERT INTO agent_review_policy(id,revision,track_decisions) VALUES(1,1,'direct')"))
            setting = {'revision':1, 'track_decisions':'direct'}
        counts = session.execute(text("SELECT count(*) AS total, sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_track_reviews")).mappings().one()
        if counts['total'] >= MAX_REVIEWS or (setting['track_decisions']=='review' and (counts['pending'] or 0) >= MAX_PENDING):
            raise HTTPException(409, 'Seznam žádostí je plný.')
        artifact, _ = _track(session, artifact_id)
        last = _latest_decision(session, artifact_id)
        if artifact.sha256 != sha or (last.sequence if last else 0) != sequence:
            raise HTTPException(409, 'Skladba nebo její rozhodnutí se změnily; načtěte je znovu.')
        session.execute(text('''INSERT INTO agent_track_reviews(id,artifact_id,decision,expected_sequence,expected_sha256,policy_revision,status,created_at)
            VALUES (:id,:artifact,:decision,:sequence,:sha,:revision,'pending',:stamp)'''),
            {'id':review_id,'artifact':artifact_id,'decision':decision,'sequence':sequence,
             'sha':sha,'revision':setting['revision'],'stamp':_now()})
        if setting['track_decisions']=='review': return {'_proposal':True}
        return None
    if (item['artifact_id'], item['decision'], item['expected_sequence'], item['expected_sha256']) != (artifact_id, decision, sequence, sha):
        raise HTTPException(409, 'Žádost neodpovídá rozhodnutí.')
    if submit_request:
        # Concurrent calls and retries never alter an existing request.
        return {'_proposal':True}
    if item['status'] == 'accepted':
        return {'sequence':item['result_sequence'], 'decision':item['decision'], 'playlist_result':item['playlist_result'], 'created_at':item['resolved_at']}
    if item['status'] != 'pending' or setting['track_decisions'] != 'review' or setting['revision'] != item['policy_revision']:
        raise HTTPException(409, 'Žádost nebo pravidlo se změnily; žádost nelze potvrdit.')
    return None


def accept_in_transaction(session, review_id, sequence, playlist_result):
    result = session.execute(text("""UPDATE agent_track_reviews SET status='accepted',result_sequence=:sequence,
        playlist_result=:result,resolved_at=:stamp WHERE id=:id AND status='pending'"""),
        {'sequence':sequence,'result':playlist_result,'stamp':_now(),'id':review_id})
    if result.rowcount != 1: raise HTTPException(409, 'Žádost se mezitím změnila.')


@router.get('/settings')
def read_settings(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return policy(session)


@router.put('/settings')
def update_settings(data: PolicyInput, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE')); old = policy(session)
    if old['revision'] != data.expected_revision: raise HTTPException(409, 'Pravidlo se změnilo; načtěte jej znovu.')
    if old['track_decisions'] != data.track_decisions:
        revision = old['revision'] + 1
        session.execute(text('''INSERT INTO agent_review_policy(id,revision,track_decisions) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,track_decisions=:mode'''), {'revision':revision,'mode':data.track_decisions})
    result = policy(session); session.commit(); return result


@router.get('/requests', response_model=list[ReviewView])
def list_requests(response: Response, status: Literal['pending','accepted','rejected'] = 'pending',
                  limit: int = Query(default=30, ge=1, le=100), offset: int = Query(default=0, ge=0, le=10000),
                  session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return [view(row) for row in session.execute(text('SELECT * FROM agent_track_reviews WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit OFFSET :offset'), {'status':status,'limit':limit,'offset':offset}).mappings()]


@router.get('/requests/{review_id}', response_model=ReviewView)
def get_request(review_id: str, response: Response, session: Session = Depends(session_for_request)):
    try: canonical_id(review_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    row = _row(session, review_id)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    response.headers['Cache-Control'] = 'private, no-store'; return view(row)


@router.post('/requests/{review_id}/accept', response_model=ReviewView)
def accept_request(review_id: str, session: Session = Depends(session_for_request)):
    try: canonical_id(review_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    row = _row(session, review_id)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] == 'accepted': return view(row)
    result = _decide_track(row['artifact_id'], DecisionInput(decision=row['decision'], expected_sequence=row['expected_sequence']),
                           session, agent=True, expected_sha256=row['expected_sha256'], review_id=review_id)
    del result
    return view(_row(session, review_id))


@router.post('/requests/{review_id}/reject', response_model=ReviewView)
def reject_request(review_id: str, session: Session = Depends(session_for_request)):
    try: canonical_id(review_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE')); row = _row(session, review_id)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] == 'accepted': raise HTTPException(409, 'Žádost již byla provedena.')
    if row['status'] == 'pending':
        session.execute(text("UPDATE agent_track_reviews SET status='rejected',resolved_at=:stamp WHERE id=:id"), {'id':review_id,'stamp':_now()})
    result = view(_row(session, review_id)); session.commit(); return result
