"""Recoverable, separately reviewed managed model removal requests."""
import json
import re
import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text

from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_model_removal_context import _file_snapshot
from newsrs.models import GenerationJob
from newsrs.models_api import ModelId
from newsrs.music_styles import canonical_id

TTL = 300
UNCERTAIN = 90
MAX_REQUESTS = 10000
MAX_OPEN = 100


class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    model: ModelId
    expected_identity: str = Field(pattern=r'^[0-9a-f]{64}$')
    expected_size_bytes: int = Field(ge=0, le=2**53-1)
    _id = field_validator('request_id')(canonical_id)


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    proposal: Proposal
    policy_revision: int = Field(ge=0, le=2147483647)
    status: Literal['pending','approved','running','executing','completed','uncertain','expired','rejected']
    removed_bytes: int | None = Field(ge=0, le=2**53-1)
    created_at: float = Field(ge=0, allow_inf_nan=False)
    expires_at: float = Field(ge=0, allow_inf_nan=False)
    started_at: float | None = Field(ge=0, allow_inf_nan=False)
    resolved_at: float | None = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def coherent(self):
        if self.expires_at - self.created_at != TTL: raise ValueError('Neplatná platnost.')
        if (self.started_at is not None) != (self.status in ('running','executing','completed','uncertain')): raise ValueError('Neplatný začátek.')
        if (self.resolved_at is not None) != (self.status in ('completed','uncertain','expired','rejected')): raise ValueError('Neplatné ukončení.')
        if (self.removed_bytes is not None) != (self.status == 'completed'): raise ValueError('Neplatný výsledek.')
        if self.status == 'completed' and self.removed_bytes != self.proposal.expected_size_bytes: raise ValueError('Nesouhlasí velikost.')
        if self.started_at is not None and self.started_at < self.created_at: raise ValueError('Neplatný začátek.')
        if self.resolved_at is not None and self.resolved_at < (self.started_at or self.created_at): raise ValueError('Neplatné ukončení.')
        return self


def _canonical(data): return json.dumps(data.model_dump(mode='json'), sort_keys=True, separators=(',', ':'), ensure_ascii=True)
def _row(session, identifier): return session.execute(text('SELECT * FROM agent_model_removal_requests WHERE id=:id'), {'id':identifier}).mappings().one_or_none()
def _view(row):
    return Review(proposal=Proposal.model_validate_json(row['input_json']), policy_revision=row['policy_revision'], status=row['status'],
                  removed_bytes=row['removed_bytes'], created_at=row['created_at'], expires_at=row['expires_at'],
                  started_at=row['started_at'], resolved_at=row['resolved_at'])
def _id(identifier):
    try: return canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None


def policy(session):
    row = session.execute(text('SELECT revision,mode FROM agent_model_removal_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}


def expire(session):
    now = time.time()
    session.execute(text("UPDATE agent_model_removal_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"), {'now':now})
    changed = session.execute(text("UPDATE agent_model_removal_requests SET status='uncertain',resolved_at=:now WHERE status IN ('running','executing') AND started_at<=:cutoff"), {'now':now,'cutoff':now-UNCERTAIN}).rowcount
    if changed:
        session.execute(text("UPDATE agent_model_removal_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved')"), {'now':now})


def lookup(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    result = _view(row); session.commit(); return result


def _check(proposal, session):
    before = _dataset_tag()
    active = session.scalar(select(GenerationJob.id).where(GenerationJob.engine.in_(['yue2','yue2_len']),
        GenerationJob.model == proposal.model, GenerationJob.status.in_(['queued','running','cancel_requested'])).limit(1))
    state, identity, size = _file_snapshot(proposal.model)
    if active is not None or state != 'present' or identity != proposal.expected_identity or size != proposal.expected_size_bytes:
        raise HTTPException(409, 'Model nebo jeho úlohy se změnily; zkontrolujte stav.')
    if before != _dataset_tag(): raise HTTPException(409, 'Datová složka se změnila.')
    return before


def submit(data, session):
    encoded = _canonical(data); session.execute(text('BEGIN IMMEDIATE')); expire(session); old = _row(session,data.request_id)
    if old:
        if old['input_json'] != encoded: raise HTTPException(409, 'Identifikátor patří jiné žádosti.')
        result = _view(old); session.commit(); return result
    counts = session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','running','executing') THEN 1 ELSE 0 END) opened FROM agent_model_removal_requests")).mappings().one()
    if counts['total'] >= MAX_REQUESTS or (counts['opened'] or 0) >= MAX_OPEN: raise HTTPException(409, 'Seznam žádostí je plný.')
    dataset = _check(data,session); setting = policy(session); now = time.time()
    session.execute(text('''INSERT INTO agent_model_removal_requests(id,input_json,dataset_tag,policy_revision,status,created_at,expires_at)
        VALUES(:id,:input,:dataset,:revision,:status,:created,:expires)'''), {'id':data.request_id,'input':encoded,'dataset':dataset,
        'revision':setting['revision'],'status':'approved' if setting['mode']=='direct' else 'pending','created':now,'expires':now+TTL})
    result = _view(_row(session,data.request_id)); session.commit(); return result


def set_policy(mode, expected_revision, session):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0 <= expected_revision < 2147483647: raise HTTPException(422,'Neplatné pravidlo.')
    session.execute(text('BEGIN IMMEDIATE')); old = policy(session)
    if old['revision'] != expected_revision: raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode'] != mode:
        session.execute(text('''INSERT INTO agent_model_removal_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''), {'revision':old['revision']+1,'mode':mode})
        session.execute(text("UPDATE agent_model_removal_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved')"), {'now':time.time()})
    result = policy(session); session.commit(); return result


def accept(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] == 'approved': result = _view(row); session.commit(); return result
    setting = policy(session)
    if row['status'] != 'pending' or setting['mode'] != 'review' or setting['revision'] != row['policy_revision']: raise HTTPException(409,'Žádost nebo pravidlo se změnilo.')
    if _check(_view(row).proposal,session) != row['dataset_tag']: raise HTTPException(409,'Datová složka se změnila.')
    session.execute(text("UPDATE agent_model_removal_requests SET status='approved' WHERE id=:id"), {'id':identifier})
    result = _view(_row(session,identifier)); session.commit(); return result


def reject(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'): raise HTTPException(409,'Žádost již byla zahájena.')
    if row['status'] != 'rejected': session.execute(text("UPDATE agent_model_removal_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"), {'id':identifier,'now':time.time()})
    result = _view(_row(session,identifier)); session.commit(); return result


def claim(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] in ('running','executing','completed','uncertain'):
        result = _view(row); session.commit(); return result,False
    if row['status'] != 'approved' or policy(session)['revision'] != row['policy_revision']: raise HTTPException(409,'Žádost není schválena nebo se změnilo pravidlo.')
    if session.execute(text("SELECT 1 FROM agent_model_removal_requests WHERE status IN ('running','executing') LIMIT 1")).first(): raise HTTPException(409,'Jiné odstranění probíhá.')
    if _check(_view(row).proposal,session) != row['dataset_tag']: raise HTTPException(409,'Datová složka se změnila.')
    session.execute(text("UPDATE agent_model_removal_requests SET status='running',started_at=:now WHERE id=:id"), {'id':identifier,'now':time.time()})
    result = _view(_row(session,identifier)); session.commit(); return result,True


def take(identifier, session):
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); expire(session); row = _row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] != 'running': result = _view(row); session.commit(); return result,None
    if policy(session)['revision'] != row['policy_revision']:
        session.execute(text("UPDATE agent_model_removal_requests SET status='uncertain',resolved_at=MAX(:now,started_at) WHERE id=:id"), {'id':identifier,'now':time.time()})
        result = _view(_row(session,identifier)); session.commit(); return result,None
    session.execute(text("UPDATE agent_model_removal_requests SET status='executing' WHERE id=:id AND status='running'"), {'id':identifier})
    result,dataset = _view(_row(session,identifier)),row['dataset_tag']; session.commit(); return result,dataset


def finish(identifier, removed_bytes, session):
    if removed_bytes is not None and (type(removed_bytes) is not int or not 0 <= removed_bytes <= 2**53-1): raise ValueError('Neplatná velikost.')
    _id(identifier); session.execute(text('BEGIN IMMEDIATE')); row = _row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if removed_bytes is not None and removed_bytes != _view(row).proposal.expected_size_bytes: removed_bytes = None
    session.execute(text("UPDATE agent_model_removal_requests SET status=:status,removed_bytes=:bytes,resolved_at=MAX(:now,started_at) WHERE id=:id AND status='executing'"),
        {'id':identifier,'status':'uncertain' if removed_bytes is None else 'completed','bytes':removed_bytes,'now':time.time()})
    result = _view(_row(session,identifier)); session.commit(); return result


def validate_backup(db):
    settings = db.execute('SELECT * FROM agent_model_removal_policy LIMIT 2').fetchall()
    rows = db.execute('SELECT * FROM agent_model_removal_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(rows)>MAX_REQUESTS: raise ValueError('Příliš mnoho žádostí.')
    revision = 0
    for row in settings:
        if row['id'] != 1 or type(row['revision']) is not int or not 1 <= row['revision'] <= 2147483647 or row['mode'] not in ('review','direct'): raise ValueError('Neplatné pravidlo.')
        revision = row['revision']
    if sum(row['status'] in ('pending','approved','running','executing') for row in rows)>MAX_OPEN or sum(row['status'] in ('running','executing') for row in rows)>1: raise ValueError('Příliš mnoho otevřených žádostí.')
    for row in rows:
        value = _view(row)
        if value.proposal.request_id != row['id'] or _canonical(value.proposal) != row['input_json'] or value.policy_revision > revision or not re.fullmatch(r'[0-9a-f]{64}',row['dataset_tag']): raise ValueError('Neplatná žádost.')
