"""Durable browser-mediated requests; never store authentication cookies."""
from datetime import datetime, timezone
import json
import re
import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text

from newsrs.agent_hls_status import _dataset_tag
from newsrs.music_styles import canonical_id

TTL = 300
UNCERTAIN = 90
FRESH = 30
MAX_REQUESTS = 10000
MAX_OPEN = 100


class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    action: Literal['observe', 'revoke']
    session_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')
    instance_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{32}$')
    revision: int | None = Field(default=None, ge=0, le=2**53-1)
    _id = field_validator('request_id')(canonical_id)

    @model_validator(mode='after')
    def coherent(self):
        values = (self.session_id, self.instance_id, self.revision)
        if (self.action == 'observe' and any(v is not None for v in values)) or (self.action == 'revoke' and any(v is None for v in values)):
            raise ValueError('Neplatné údaje o relaci.')
        return self


class SessionInfo(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(pattern=r'^[0-9a-f]{32}$')
    age_seconds: int = Field(ge=0, le=43200)
    idle_seconds: int = Field(ge=0, le=1800)


class Snapshot(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    instance_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    revision: int = Field(ge=0, le=2**53-1)
    sessions: list[SessionInfo] = Field(min_length=1, max_length=20)
    observed_at: float = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def unique(self):
        if len({x.id for x in self.sessions}) != len(self.sessions):
            raise ValueError('Duplicitní relace.')
        return self


class Result(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    snapshot: Snapshot | None = None
    revocation: Literal['revoked', 'stale', 'current', 'missing', 'unauthorized'] | None = None

    @model_validator(mode='after')
    def one_result(self):
        if (self.snapshot is None) == (self.revocation is None): raise ValueError('Neplatný výsledek.')
        return self


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    proposal: Proposal
    policy_revision: int = Field(ge=0, le=2147483647)
    status: Literal['pending','approved','executing','completed','uncertain','expired','rejected']
    result: Result | None
    result_fresh: bool | None
    created_at: float = Field(ge=0, allow_inf_nan=False)
    expires_at: float = Field(ge=0, allow_inf_nan=False)
    started_at: float | None = Field(ge=0, allow_inf_nan=False)
    resolved_at: float | None = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def coherent(self):
        if self.expires_at - self.created_at != TTL: raise ValueError('Neplatná platnost.')
        if (self.started_at is not None) != (self.status in ('executing','completed','uncertain')): raise ValueError('Neplatný začátek.')
        if (self.resolved_at is not None) != (self.status in ('completed','uncertain','expired','rejected')): raise ValueError('Neplatné ukončení.')
        if self.started_at is not None and self.started_at < self.created_at: raise ValueError('Neplatný začátek.')
        if self.resolved_at is not None and self.resolved_at < (self.started_at or self.created_at): raise ValueError('Neplatné ukončení.')
        if self.status != 'completed' and (self.result is not None or self.result_fresh is not None): raise ValueError('Neplatný výsledek.')
        if self.status == 'completed' and self.result is None and self.result_fresh is not False: raise ValueError('Chybí výsledek.')
        return self


def _canonical(data):
    return json.dumps(data.model_dump(mode='json'), sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _id(value):
    try: return canonical_id(value)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None


def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_session_requests WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def _view(row, *, now=None):
    proposal = Proposal.model_validate_json(row['input_json'])
    result = Result.model_validate_json(row['output_json']) if row['output_json'] is not None else None
    now = time.time() if now is None else now
    fresh = None
    if result is not None and result.snapshot is not None:
        fresh = 0 <= now - result.snapshot.observed_at <= FRESH
        if not fresh: result = None
    return Review(proposal=proposal, policy_revision=row['policy_revision'], status=row['status'], result=result,
                  result_fresh=fresh, created_at=row['created_at'], expires_at=row['expires_at'],
                  started_at=row['started_at'], resolved_at=row['resolved_at'])


def policy(session):
    row = session.execute(text('SELECT revision,mode FROM agent_session_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0, 'mode':'review'}


def expire(session):
    now = time.time()
    session.execute(text("UPDATE agent_session_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved') AND expires_at<=:now"), {'now':now})
    session.execute(text("UPDATE agent_session_requests SET status='uncertain',resolved_at=MAX(:now,started_at) WHERE status='executing' AND started_at<=:cutoff"), {'now':now,'cutoff':now-UNCERTAIN})


def lookup(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session)
    row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    result = _view(row); session.commit(); return result


def submit(data, session):
    encoded = _canonical(data); session.execute(text('BEGIN IMMEDIATE')); expire(session)
    old = _row(session, data.request_id)
    if old:
        if old['input_json'] != encoded: raise HTTPException(409, 'Identifikátor patří jiné žádosti.')
        result = _view(old); session.commit(); return result
    counts = session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','executing') THEN 1 ELSE 0 END) opened FROM agent_session_requests")).mappings().one()
    if counts['total'] >= MAX_REQUESTS or (counts['opened'] or 0) >= MAX_OPEN: raise HTTPException(409, 'Seznam žádostí je plný.')
    setting = policy(session); now = time.time()
    status = 'approved' if data.action == 'observe' or setting['mode'] == 'direct' else 'pending'
    session.execute(text('''INSERT INTO agent_session_requests(id,input_json,dataset_tag,policy_revision,status,created_at,expires_at)
        VALUES(:id,:input,:dataset,:revision,:status,:created,:expires)'''), {'id':data.request_id,'input':encoded,
        'dataset':_dataset_tag(),'revision':setting['revision'],'status':status,'created':now,'expires':now+TTL})
    result = _view(_row(session,data.request_id)); session.commit(); return result


def set_policy(mode, expected_revision, session):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0 <= expected_revision < 2147483647: raise HTTPException(422, 'Neplatné pravidlo.')
    session.execute(text('BEGIN IMMEDIATE')); old = policy(session)
    if old['revision'] != expected_revision: raise HTTPException(409, 'Pravidlo se změnilo.')
    if old['mode'] != mode:
        session.execute(text('''INSERT INTO agent_session_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''), {'revision':old['revision']+1,'mode':mode})
        session.execute(text("UPDATE agent_session_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved') AND json_extract(input_json,'$.action')='revoke'"), {'now':time.time()})
    result = policy(session); session.commit(); return result


def decide(identifier, accept, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session,identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    proposal = Proposal.model_validate_json(row['input_json']); setting = policy(session)
    if proposal.action != 'revoke' or row['status'] not in ('pending','approved') or row['policy_revision'] != setting['revision']:
        raise HTTPException(409, 'Žádost nebo pravidlo se změnilo.')
    if accept and (row['status'] != 'pending' or setting['mode'] != 'review'): raise HTTPException(409, 'Žádost nelze schválit.')
    if accept:
        session.execute(text("UPDATE agent_session_requests SET status='approved' WHERE id=:id"), {'id':identifier})
    else:
        session.execute(text("UPDATE agent_session_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"), {'id':identifier,'now':time.time()})
    result = _view(_row(session,identifier)); session.commit(); return result


def claim(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session,identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] != 'approved':
        result = _view(row); session.commit(); return result, False
    proposal = Proposal.model_validate_json(row['input_json'])
    if row['dataset_tag'] != _dataset_tag() or (proposal.action == 'revoke' and row['policy_revision'] != policy(session)['revision']):
        session.execute(text("UPDATE agent_session_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE id=:id"), {'id':identifier,'now':time.time()})
        result = _view(_row(session,identifier)); session.commit(); return result, False
    session.execute(text("UPDATE agent_session_requests SET status='executing',started_at=:now WHERE id=:id"), {'id':identifier,'now':time.time()})
    result = _view(_row(session,identifier)); session.commit(); return result, True


def execute_claimed(identifier, token, control, session):
    """Hold the DB write lock across policy check and the local memory change."""
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session,identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    if row['status'] != 'executing':
        result = _view(row); session.commit(); return result
    proposal = Proposal.model_validate_json(row['input_json'])
    if (row['dataset_tag'] != _dataset_tag() or time.time() >= row['started_at'] + UNCERTAIN
            or (proposal.action == 'revoke' and row['policy_revision'] != policy(session)['revision'])):
        session.execute(text("UPDATE agent_session_requests SET status='uncertain',resolved_at=MAX(:now,started_at) WHERE id=:id"), {'id':identifier,'now':time.time()})
        result = _view(_row(session,identifier)); session.commit(); return result
    if proposal.action == 'observe':
        snapshot = control.agent_snapshot(token)
        if snapshot is None:
            result_data = Result(revocation='unauthorized')
        else:
            result_data = Result(snapshot=Snapshot(**snapshot, observed_at=time.time()))
    else:
        outcome = control.agent_revoke_other(token, proposal.session_id, proposal.instance_id, proposal.revision)
        if outcome == 'revoked':
            stamp = datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')
            session.execute(text("INSERT INTO access_events(created_at,action,session_ref) VALUES(:stamp,'logout',:ref)"), {'stamp':stamp,'ref':proposal.session_id})
        result_data = Result(revocation=outcome)
    session.execute(text("UPDATE agent_session_requests SET status='completed',output_json=:output,resolved_at=MAX(:now,started_at) WHERE id=:id AND status='executing'"),
                    {'id':identifier,'output':_canonical(result_data),'now':time.time()})
    result = _view(_row(session,identifier)); session.commit(); return result


def validate_backup(db):
    settings = db.execute('SELECT * FROM agent_session_policy LIMIT 2').fetchall()
    rows = db.execute('SELECT * FROM agent_session_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(rows)>MAX_REQUESTS: raise ValueError('Příliš mnoho žádostí.')
    revision = 0
    for row in settings:
        if row['id'] != 1 or type(row['revision']) is not int or not 1 <= row['revision'] <= 2147483647 or row['mode'] not in ('review','direct'): raise ValueError('Neplatné pravidlo.')
        revision = row['revision']
    if sum(row['status'] in ('pending','approved','executing') for row in rows)>MAX_OPEN: raise ValueError('Příliš mnoho otevřených žádostí.')
    for row in rows:
        proposal = Proposal.model_validate_json(row['input_json'])
        result = Result.model_validate_json(row['output_json']) if row['output_json'] is not None else None
        view = _view(row, now=row['resolved_at'] or row['created_at'])
        if (proposal.request_id != row['id'] or _canonical(proposal) != row['input_json'] or view.policy_revision > revision
                or not re.fullmatch(r'[0-9a-f]{64}',row['dataset_tag']) or row['expires_at'] - row['created_at'] != TTL
                or (row['status'] == 'completed') != (result is not None)
                or (result is not None and _canonical(result) != row['output_json'])
                or (result is not None and proposal.action == 'revoke' and result.revocation is None)
                or (result is not None and proposal.action == 'observe' and result.snapshot is None and result.revocation != 'unauthorized')
                or (result is not None and result.snapshot is not None and not row['started_at'] <= result.snapshot.observed_at <= row['resolved_at'])):
            raise ValueError('Neplatná žádost.')
