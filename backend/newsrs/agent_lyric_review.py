"""Recoverable agent lyric approvals governed by the user's policy."""
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.lyrics import ApproveInput, _approve_locked, _current, _document, _document_sources_confirmed
from newsrs.music_styles import canonical_id

router = APIRouter(prefix='/api/v1/agent-lyric-reviews', tags=['agent-lyric-reviews'])
MAX_REQUESTS = 10000
MAX_PENDING = 100

class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['direct', 'review']
    expected_revision: int = Field(ge=0, lt=2147483647)

class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    expected_revision_id: str
    _ids = field_validator('request_id', 'expected_revision_id')(canonical_id)

class Review(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    document_id: str
    expected_revision_id: str
    policy_revision: int = Field(ge=1, le=2147483647)
    status: Literal['pending', 'accepted', 'rejected']
    result_revision_id: str | None
    changed: bool | None
    created_at: str
    resolved_at: str | None
    _ids = field_validator('id', 'document_id', 'expected_revision_id')(canonical_id)
    @field_validator('result_revision_id')
    @classmethod
    def result_id(cls, value):
        return canonical_id(value) if value is not None else None
    @model_validator(mode='after')
    def consistent(self):
        if timestamp(self.created_at) != self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at) != self.resolved_at):
            raise ValueError('Neplatný čas žádosti.')
        if self.status in ('pending', 'rejected'):
            if self.result_revision_id is not None or self.changed is not None or (self.resolved_at is None) != (self.status == 'pending'):
                raise ValueError('Neplatný stav žádosti.')
        elif self.resolved_at is None or self.changed is None or self.result_revision_id is None or ((self.result_revision_id != self.expected_revision_id) != self.changed):
            raise ValueError('Neplatný výsledek žádosti.')
        return self

def _now(): return timestamp(datetime.now(timezone.utc).isoformat())
def policy(session):
    row = session.execute(text('SELECT revision,mode FROM agent_lyric_review_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision': 0, 'mode': 'review'}
def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_lyric_review_requests WHERE id=:id'), {'id': identifier}).mappings().one_or_none()
def _view(row):
    data = dict(row)
    if data['changed'] is not None:
        if type(data['changed']) is not int or data['changed'] not in (0, 1): raise ValueError('Neplatná změna.')
        data['changed'] = bool(data['changed'])
    return Review.model_validate(data)
def _id(value):
    try: return canonical_id(value)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None

def lookup(identifier, session):
    row = _row(session, _id(identifier))
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    return _view(row)

def _accept_locked(session, row):
    lyric = _approve_locked(row['document_id'], ApproveInput(expected_revision_id=row['expected_revision_id']), session)
    changed = lyric.current.id != row['expected_revision_id']
    updated = session.execute(text("UPDATE agent_lyric_review_requests SET status='accepted',result_revision_id=:result,changed=:changed,resolved_at=:stamp WHERE id=:id AND status='pending'"),
        {'result': lyric.current.id, 'changed': int(changed), 'stamp': _now(), 'id': row['id']})
    if updated.rowcount != 1: raise HTTPException(409, 'Žádost se mezitím změnila.')

def propose(document_id, data, session):
    _id(document_id)
    session.execute(text('BEGIN IMMEDIATE'))
    old = _row(session, data.request_id)
    if old:
        if (old['document_id'], old['expected_revision_id']) != (document_id, data.expected_revision_id):
            raise HTTPException(409, 'Identifikátor již patří jiné žádosti.')
        result = _view(old); session.commit(); return result
    setting = policy(session)
    if setting['revision'] == 0:
        session.execute(text("INSERT INTO agent_lyric_review_policy(id,revision,mode) VALUES(1,1,'review')"))
        setting = {'revision': 1, 'mode': 'review'}
    counts = session.execute(text("SELECT count(*) total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending FROM agent_lyric_review_requests")).mappings().one()
    if counts['total'] >= MAX_REQUESTS or (setting['mode'] == 'review' and (counts['pending'] or 0) >= MAX_PENDING):
        raise HTTPException(409, 'Seznam žádostí je plný.')
    document = _document(session, document_id)
    if _current(session, document_id).id != data.expected_revision_id or not _document_sources_confirmed(session, document):
        raise HTTPException(409, 'Text nebo jeho zdroje se změnily. Načtěte stav znovu.')
    session.execute(text('''INSERT INTO agent_lyric_review_requests(id,document_id,expected_revision_id,policy_revision,status,created_at)
        VALUES(:id,:document,:revision,:policy,'pending',:stamp)'''),
        {'id': data.request_id, 'document': document_id, 'revision': data.expected_revision_id, 'policy': setting['revision'], 'stamp': _now()})
    if setting['mode'] == 'direct': _accept_locked(session, _row(session, data.request_id))
    result = _view(_row(session, data.request_id)); session.commit(); return result

def validate_backup(db):
    policies = db.execute('SELECT * FROM agent_lyric_review_policy LIMIT 2').fetchall()
    rows = db.execute('SELECT * FROM agent_lyric_review_requests LIMIT ?', (MAX_REQUESTS + 1,)).fetchall()
    if len(policies) > 1 or len(rows) > MAX_REQUESTS: raise ValueError
    revision = 0
    if policies:
        p = dict(policies[0]); revision = p['revision']
        if p['id'] != 1 or type(revision) is not int or not 1 <= revision <= 2147483647 or p['mode'] not in ('direct', 'review'): raise ValueError
    if sum(row['status'] == 'pending' for row in rows) > MAX_PENDING: raise ValueError
    for row in rows:
        item = _view(row)
        if item.policy_revision > revision: raise ValueError
        original = db.execute('SELECT document_id,sequence,title,body,status FROM lyric_revisions WHERE id=?', (item.expected_revision_id,)).fetchone()
        if not original or original['document_id'] != item.document_id: raise ValueError
        if item.status == 'accepted':
            result = db.execute('SELECT document_id,sequence,title,body,status FROM lyric_revisions WHERE id=?', (item.result_revision_id,)).fetchone()
            if (not result or result['document_id'] != item.document_id or result['status'] != 'approved' or
                result['sequence'] != original['sequence'] + int(item.changed) or
                result['title'] != original['title'] or result['body'] != original['body']): raise ValueError

@router.get('/settings')
def read_settings(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return policy(session)

@router.put('/settings')
def update_settings(data: PolicyInput, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE')); old = policy(session)
    if old['revision'] != data.expected_revision: raise HTTPException(409, 'Pravidlo se změnilo; načtěte jej znovu.')
    if old['mode'] != data.mode:
        session.execute(text('''INSERT INTO agent_lyric_review_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''), {'revision': old['revision'] + 1, 'mode': data.mode})
    result = policy(session); session.commit(); return result

@router.get('/requests', response_model=list[Review])
def list_requests(response: Response, status: Literal['pending', 'accepted', 'rejected'] = 'pending',
                  limit: int = Query(default=100, ge=1, le=100), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return [_view(row) for row in session.execute(text('SELECT * FROM agent_lyric_review_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'), {'status': status, 'limit': limit}).mappings()]

@router.get('/requests/{identifier}', response_model=Review)
def get_request(identifier: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return lookup(identifier, session)

@router.post('/requests/{identifier}/accept', response_model=Review)
def accept(identifier: str, session: Session = Depends(session_for_request)):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] == 'accepted': result = _view(row); session.commit(); return result
    setting = policy(session)
    if row['status'] != 'pending' or setting['mode'] != 'review' or setting['revision'] != row['policy_revision']:
        raise HTTPException(409, 'Žádost nebo pravidlo se změnily; žádost nelze potvrdit.')
    _accept_locked(session, row)
    result = _view(_row(session, identifier)); session.commit(); return result

@router.post('/requests/{identifier}/reject', response_model=Review)
def reject(identifier: str, session: Session = Depends(session_for_request)):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] == 'accepted': raise HTTPException(409, 'Žádost již byla provedena.')
    if row['status'] == 'pending':
        session.execute(text("UPDATE agent_lyric_review_requests SET status='rejected',resolved_at=:stamp WHERE id=:id"), {'id': identifier, 'stamp': _now()})
    result = _view(_row(session, identifier)); session.commit(); return result
