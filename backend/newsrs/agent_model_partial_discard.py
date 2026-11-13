"""Recoverable journal for reviewed removal of exact partial model files."""
import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text

from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_model_partials_context import Context
from newsrs.music_styles import canonical_id

TTL=300
UNCERTAIN=90
MAX_REQUESTS=10000
MAX_OPEN=100


class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    context:Context
    _id=field_validator('request_id')(canonical_id)
    @model_validator(mode='after')
    def usable(self):
        if self.context.state!='available' or self.context.files is None:raise ValueError('Stav souborů není dostupný.')
        return self


class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    proposal:Proposal
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','approved','executing','applying','completed','uncertain','expired','rejected']
    removed_bytes:int|None=Field(ge=0,le=2**53-1)
    created_at:float=Field(ge=0,allow_inf_nan=False)
    expires_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False)
    resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    @model_validator(mode='after')
    def coherent(self):
        if self.expires_at-self.created_at!=TTL:raise ValueError('Neplatná platnost.')
        if (self.started_at is not None)!=(self.status in ('executing','applying','completed','uncertain')):raise ValueError('Neplatný začátek.')
        if (self.resolved_at is not None)!=(self.status in ('completed','uncertain','expired','rejected')):raise ValueError('Neplatné ukončení.')
        if (self.removed_bytes is not None)!=(self.status=='completed'):raise ValueError('Neplatný výsledek.')
        if self.removed_bytes is not None and self.removed_bytes!=sum(x.size_bytes or 0 for x in self.proposal.context.files):raise ValueError('Nesouhlasí velikost.')
        if self.started_at is not None and self.started_at<self.created_at:raise ValueError('Neplatný začátek.')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Neplatné ukončení.')
        return self


def _canonical(data):return json.dumps(data.model_dump(mode='json'),sort_keys=True,separators=(',',':'),ensure_ascii=True)
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_model_partial_discard_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):return Review(proposal=Proposal.model_validate_json(row['input_json']),policy_revision=row['policy_revision'],status=row['status'],removed_bytes=row['removed_bytes'],created_at=row['created_at'],expires_at=row['expires_at'],started_at=row['started_at'],resolved_at=row['resolved_at'])
def _id(value):
    try:return canonical_id(value)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None


def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_model_partial_discard_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}


def expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_model_partial_discard_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':now})
    session.execute(text("UPDATE agent_model_partial_discard_requests SET status='uncertain',resolved_at=MAX(:now,started_at) WHERE status IN ('executing','applying') AND started_at<=:cutoff"),{'now':now,'cutoff':now-UNCERTAIN})


def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result


def submit(data,session):
    encoded=_canonical(data);session.execute(text('BEGIN IMMEDIATE'));expire(session);old=_row(session,data.request_id)
    if old:
        if old['input_json']!=encoded:raise HTTPException(409,'Identifikátor patří jiné žádosti.')
        result=_view(old);session.commit();return result
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','executing','applying') THEN 1 ELSE 0 END) opened FROM agent_model_partial_discard_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['opened'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    now=time.time()
    if not 0<=now-data.context.observed_at<=30:raise HTTPException(409,'Snímek souborů zastaral.')
    setting=policy(session)
    session.execute(text('''INSERT INTO agent_model_partial_discard_requests(id,input_json,dataset_tag,policy_revision,status,created_at,expires_at)
        VALUES(:id,:input,:dataset,:revision,:status,:created,:expires)'''),{'id':data.request_id,'input':encoded,'dataset':_dataset_tag(),
        'revision':setting['revision'],'status':'approved' if setting['mode']=='direct' else 'pending','created':now,'expires':now+TTL})
    result=_view(_row(session,data.request_id));session.commit();return result


def set_policy(mode,expected_revision,session):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0<=expected_revision<2147483647:raise HTTPException(422,'Neplatné pravidlo.')
    session.execute(text('BEGIN IMMEDIATE'));expire(session);old=policy(session)
    if old['revision']!=expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=mode:
        if session.execute(text("SELECT 1 FROM agent_model_partial_discard_requests WHERE status IN ('executing','applying') LIMIT 1")).first():raise HTTPException(409,'Odstraňování právě probíhá.')
        session.execute(text('''INSERT INTO agent_model_partial_discard_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':mode})
        session.execute(text("UPDATE agent_model_partial_discard_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved')"),{'now':time.time()})
    result=policy(session);session.commit();return result


def decide(identifier,accept,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    setting=policy(session)
    if row['status'] not in ('pending','approved') or row['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnilo.')
    if accept and (row['status']!='pending' or setting['mode']!='review'):raise HTTPException(409,'Žádost nelze schválit.')
    if accept:session.execute(text("UPDATE agent_model_partial_discard_requests SET status='approved' WHERE id=:id"),{'id':identifier})
    else:session.execute(text("UPDATE agent_model_partial_discard_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result


def claim(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']!='approved':result=_view(row);session.commit();return result,None
    if row['dataset_tag']!=_dataset_tag() or row['policy_revision']!=policy(session)['revision']:
        session.execute(text("UPDATE agent_model_partial_discard_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'id':identifier,'now':time.time()})
        result=_view(_row(session,identifier));session.commit();return result,None
    nonce=secrets.token_hex(32);digest=hashlib.sha256(bytes.fromhex(nonce)).hexdigest()
    session.execute(text("UPDATE agent_model_partial_discard_requests SET status='executing',dispatch_hash=:digest,started_at=:now WHERE id=:id"),{'id':identifier,'digest':digest,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result,nonce


def take(identifier,nonce,session):
    _id(identifier)
    if not isinstance(nonce,str) or not re.fullmatch(r'[0-9a-f]{64}',nonce):raise HTTPException(422,'Neplatné předání.')
    digest=hashlib.sha256(bytes.fromhex(nonce)).hexdigest();session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']!='executing' or not hmac.compare_digest(row['dispatch_hash'],digest):result=_view(row);session.commit();return result,False
    if row['dataset_tag']!=_dataset_tag() or row['policy_revision']!=policy(session)['revision']:
        session.execute(text("UPDATE agent_model_partial_discard_requests SET status='uncertain',resolved_at=MAX(:now,started_at) WHERE id=:id"),{'id':identifier,'now':time.time()})
        result=_view(_row(session,identifier));session.commit();return result,False
    session.execute(text("UPDATE agent_model_partial_discard_requests SET status='applying' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result,True


def finish(identifier,removed_bytes,session):
    if removed_bytes is not None and (type(removed_bytes) is not int or not 0<=removed_bytes<=2**53-1):raise ValueError('Neplatný výsledek.')
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='applying':
        proposal=Proposal.model_validate_json(row['input_json'])
        if removed_bytes is not None and removed_bytes!=sum(x.size_bytes or 0 for x in proposal.context.files):removed_bytes=None
        session.execute(text("UPDATE agent_model_partial_discard_requests SET status=:status,removed_bytes=:bytes,resolved_at=MAX(:now,started_at) WHERE id=:id"),
                        {'id':identifier,'status':'completed' if removed_bytes is not None else 'uncertain','bytes':removed_bytes,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result


def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_model_partial_discard_policy LIMIT 2').fetchall()
    rows=db.execute('SELECT * FROM agent_model_partial_discard_requests LIMIT ?',(MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(rows)>MAX_REQUESTS:raise ValueError('Příliš mnoho žádostí.')
    revision=0
    for row in settings:
        if row['id']!=1 or type(row['revision']) is not int or not 1<=row['revision']<=2147483647 or row['mode'] not in ('review','direct'):raise ValueError('Neplatné pravidlo.')
        revision=row['revision']
    if sum(row['status'] in ('pending','approved','executing','applying') for row in rows)>MAX_OPEN:raise ValueError('Příliš mnoho otevřených žádostí.')
    for row in rows:
        view=_view(row);needs_hash=row['status'] in ('executing','applying','completed','uncertain')
        if (view.proposal.request_id!=row['id'] or _canonical(view.proposal)!=row['input_json'] or view.policy_revision>revision
                or not re.fullmatch(r'[0-9a-f]{64}',row['dataset_tag'])
                or (needs_hash and (not isinstance(row['dispatch_hash'],str) or not re.fullmatch(r'[0-9a-f]{64}',row['dispatch_hash'])))
                or (not needs_hash and row['dispatch_hash'] is not None)):raise ValueError('Neplatná žádost.')
