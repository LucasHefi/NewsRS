"""Recoverable, revision-fenced agent requests to change playlist rules."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.models import PlaylistRules
from newsrs.music_styles import canonical_id

router = APIRouter(prefix='/api/v1/agent-playlist-rules', tags=['agent-playlist-rules'])
MAX_REQUESTS = 10000
MAX_PENDING = 100


class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['direct', 'review']
    expected_revision: int = Field(ge=0, lt=2147483647)


class RequestInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str = Field(min_length=36, max_length=36)
    expected_revision: int = Field(ge=0, lt=2147483647)
    repeat: bool
    skip_invalid: bool
    auto_add_approved: bool
    _id = field_validator('request_id')(canonical_id)


class RequestView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    expected_revision: int
    repeat: bool
    skip_invalid: bool
    auto_add_approved: bool
    policy_revision: int
    status: Literal['pending', 'accepted', 'rejected']
    result_revision: int | None
    created_at: str
    resolved_at: str | None


def _now(): return timestamp(datetime.now(timezone.utc).isoformat())


def policy(session):
    row = session.execute(text('SELECT revision,mode FROM agent_playlist_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0, 'mode':'review'}


def _get(session, identifier):
    return session.execute(text('SELECT * FROM agent_playlist_rule_requests WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def _view(row):
    data = dict(row)
    for field in ('repeat', 'skip_invalid', 'auto_add_approved'):
        if type(data[field]) is not int or data[field] not in (0,1): raise ValueError('Invalid rule boolean')
        data[field] = bool(data[field])
    return RequestView.model_validate(data)


def _apply(session, row):
    rules = session.get(PlaylistRules, 'main')
    revision = rules.revision if rules else 0
    if revision != row['expected_revision']:
        raise HTTPException(409, 'Pravidla playlistu se změnila; načtěte je znovu.')
    if rules is None:
        rules = PlaylistRules(id='main', repeat=bool(row['repeat']), skip_invalid=bool(row['skip_invalid']),
                              auto_add_approved=bool(row['auto_add_approved']), revision=revision+1)
        session.add(rules)
    else:
        rules.repeat = bool(row['repeat']); rules.skip_invalid = bool(row['skip_invalid'])
        rules.auto_add_approved = bool(row['auto_add_approved']); rules.revision = revision+1
    session.execute(text("UPDATE agent_playlist_rule_requests SET status='accepted',result_revision=:revision,resolved_at=:stamp WHERE id=:id AND status='pending'"),
                    {'revision':revision+1,'stamp':_now(),'id':row['id']})
    session.flush()


def submit(data: RequestInput, session: Session):
    session.execute(text('BEGIN IMMEDIATE'))
    old = _get(session, data.request_id)
    if old:
        if (old['expected_revision'], old['repeat'], old['skip_invalid'], old['auto_add_approved']) != (data.expected_revision, data.repeat, data.skip_invalid, data.auto_add_approved):
            raise HTTPException(409, 'Identifikátor již patří jiné žádosti.')
        result = _view(old); session.commit(); return result
    setting = policy(session)
    counts = session.execute(text("SELECT count(*) AS total, sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_playlist_rule_requests")).mappings().one()
    if counts['total'] >= MAX_REQUESTS or (counts['pending'] or 0) >= MAX_PENDING:
        raise HTTPException(409, 'Seznam žádostí je plný.')
    rules = session.get(PlaylistRules, 'main')
    if (rules.revision if rules else 0) != data.expected_revision:
        raise HTTPException(409, 'Pravidla playlistu se změnila; načtěte je znovu.')
    session.execute(text('''INSERT INTO agent_playlist_rule_requests(id,expected_revision,repeat,skip_invalid,auto_add_approved,policy_revision,status,created_at)
        VALUES (:id,:rev,:repeat,:skip,:auto,:policy,'pending',:stamp)'''),
        {'id':data.request_id,'rev':data.expected_revision,'repeat':int(data.repeat),'skip':int(data.skip_invalid),
         'auto':int(data.auto_add_approved),'policy':setting['revision'],'stamp':_now()})
    if setting['mode'] == 'direct': _apply(session, _get(session, data.request_id))
    result = _view(_get(session, data.request_id)); session.commit(); return result


def lookup(identifier, session):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    row = _get(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    return _view(row)


def validate_backup(db):
    policies = db.execute('SELECT * FROM agent_playlist_policy LIMIT 2').fetchall()
    rows = db.execute('SELECT * FROM agent_playlist_rule_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(policies)>1 or len(rows)>MAX_REQUESTS: raise ValueError
    revision = 0
    if policies:
        p = dict(policies[0]); revision = p['revision']
        if p['id'] != 1 or type(revision) is not int or not 1 <= revision <= 2147483647 or p['mode'] not in ('direct','review'): raise ValueError
    current = db.execute("SELECT revision FROM playlist_rules WHERE id='main'").fetchone()
    current_revision = current['revision'] if current else 0
    for row in rows:
        item = _view(row)
        if str(UUID(item.id)) != item.id or not 0 <= item.expected_revision < 2147483647 or not 0 <= item.policy_revision <= revision: raise ValueError
        if timestamp(item.created_at) != item.created_at or (item.resolved_at is not None and timestamp(item.resolved_at) != item.resolved_at): raise ValueError
        if item.status == 'pending' and (item.result_revision is not None or item.resolved_at is not None): raise ValueError
        if item.status == 'rejected' and (item.result_revision is not None or item.resolved_at is None): raise ValueError
        if item.status == 'accepted' and (item.result_revision != item.expected_revision+1 or item.result_revision > current_revision or item.resolved_at is None): raise ValueError


@router.get('/settings')
def read_settings(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return policy(session)


@router.put('/settings')
def update_settings(data: PolicyInput, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE')); old = policy(session)
    if old['revision'] != data.expected_revision: raise HTTPException(409, 'Pravidlo se změnilo; načtěte jej znovu.')
    if old['mode'] != data.mode:
        session.execute(text('''INSERT INTO agent_playlist_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''), {'revision':old['revision']+1,'mode':data.mode})
    result = policy(session); session.commit(); return result


@router.get('/requests', response_model=list[RequestView])
def list_requests(response: Response, status: Literal['pending','accepted','rejected']='pending',
                  limit: int=Query(default=100, ge=1, le=100), session: Session=Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    return [_view(row) for row in session.execute(text('SELECT * FROM agent_playlist_rule_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'), {'status':status,'limit':limit}).mappings()]


@router.get('/requests/{identifier}', response_model=RequestView)
def get_request(identifier: str, response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return lookup(identifier, session)


@router.post('/requests/{identifier}/accept', response_model=RequestView)
def accept(identifier: str, session: Session=Depends(session_for_request)):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE')); row = _get(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] == 'accepted': result = _view(row); session.commit(); return result
    setting = policy(session)
    if row['status'] != 'pending' or setting['mode'] != 'review' or setting['revision'] != row['policy_revision']:
        raise HTTPException(409, 'Žádost nebo pravidlo se změnily; žádost nelze potvrdit.')
    _apply(session, row); result = _view(_get(session, identifier)); session.commit(); return result


@router.post('/requests/{identifier}/reject', response_model=RequestView)
def reject(identifier: str, session: Session=Depends(session_for_request)):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE')); row = _get(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] == 'accepted': raise HTTPException(409, 'Žádost již byla provedena.')
    if row['status'] == 'pending':
        session.execute(text("UPDATE agent_playlist_rule_requests SET status='rejected',resolved_at=:stamp WHERE id=:id"), {'id':identifier,'stamp':_now()})
    result = _view(_get(session, identifier)); session.commit(); return result
