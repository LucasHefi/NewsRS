"""Durable one-shot proposals to remove marked verification leftovers."""
from datetime import datetime,timedelta,timezone
from typing import Literal
import sys
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from newsrs import backup_verify_cleanup as cleanup
from newsrs.backup_bundle import BackupError
from newsrs.music_styles import canonical_id

MAX_REQUESTS=10000
MAX_PENDING=100
UNCERTAIN_SECONDS=300

class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    name:str=Field(pattern=r'^\.newsrs-verify-[a-z0-9_]{8}$')
    token:str=Field(pattern=r'^[a-f0-9]{32}$')
    revision:str=Field(pattern=r'^[a-f0-9]{64}$')
    size_bytes:int=Field(ge=0,le=2**53-1)
    expected_policy_revision:int=Field(ge=0,le=2147483647)
    _id=field_validator('request_id')(canonical_id)

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    name:str=Field(pattern=r'^\.newsrs-verify-[a-z0-9_]{8}$')
    token:str=Field(pattern=r'^[a-f0-9]{32}$')
    revision:str=Field(pattern=r'^[a-f0-9]{64}$')
    size_bytes:int=Field(ge=0,le=2**53-1)
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','removing','completed','uncertain','rejected']
    created_at:str
    started_at:str|None
    resolved_at:str|None
    _id=field_validator('id')(canonical_id)
    @field_validator('created_at','started_at','resolved_at')
    @classmethod
    def date(cls,value):
        if value is not None:
            parsed=datetime.fromisoformat(value)
            if parsed.utcoffset()!=timedelta(0) or parsed.isoformat()!=value:raise ValueError('Invalid UTC time')
        return value
    @model_validator(mode='after')
    def coherent(self):
        if (self.started_at is not None)!=(self.status in ('removing','completed','uncertain')) or (self.resolved_at is not None)!=(self.status in ('completed','uncertain','rejected')):raise ValueError('Invalid receipt state')
        if self.started_at and self.started_at<self.created_at:raise ValueError('Invalid start')
        if self.resolved_at and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Invalid resolution')
        return self

def now():return datetime.now(timezone.utc).isoformat()
def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_backup_cleanup_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def _row(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID žádosti.') from None
    return session.execute(text('SELECT * FROM agent_backup_cleanup_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):return Receipt.model_validate(dict(row))
def _expire(session):
    cutoff=(datetime.now(timezone.utc)-timedelta(seconds=UNCERTAIN_SECONDS)).isoformat()
    session.execute(text("UPDATE agent_backup_cleanup_requests SET status='uncertain',resolved_at=MAX(:now,started_at) WHERE status='removing' AND started_at<=:cutoff"),{'now':now(),'cutoff':cutoff})
def read(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result

def _candidate(proposal):
    if not sys.platform.startswith('linux'):raise HTTPException(501,'Agentní úklid je dostupný pouze v Linuxu.')
    from newsrs.backup_api import _directory
    try:
        root=_directory('backups')
        with cleanup.operation_lock(root):
            import os
            parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                fd,_,token,total=cleanup.inspect(parent,proposal.name);os.close(fd)
            finally:os.close(parent)
        if (token,total['revision'],total['bytes'])!=(proposal.token,proposal.revision,proposal.size_bytes):raise HTTPException(409,'Dočasná kopie se změnila.')
    except cleanup.Busy:raise HTTPException(409,'Kontrola zálohy nebo úklid právě probíhá.') from None
    except (OSError,ValueError,UnicodeError,BackupError,cleanup.Unsafe):raise HTTPException(409,'Dočasnou kopii nelze bezpečně ověřit.') from None

def _perform(row,session):
    from newsrs.backup_api import _directory
    receipt=_view(row)
    session.execute(text("UPDATE agent_backup_cleanup_requests SET status='removing',started_at=MAX(:now,created_at) WHERE id=:id AND status='pending'"),{'id':receipt.id,'now':now()});session.commit()
    result='uncertain'
    try:
        cleanup.remove_candidate(_directory('backups'),receipt.name,receipt.token,receipt.revision)
        result='completed'
    except Exception:pass
    session.execute(text('BEGIN IMMEDIATE'))
    session.execute(text("UPDATE agent_backup_cleanup_requests SET status=:result,resolved_at=MAX(:now,started_at) WHERE id=:id AND status='removing'"),{'result':result,'now':now(),'id':receipt.id})
    answer=_view(_row(session,receipt.id));session.commit();return answer

def submit(proposal,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=_row(session,proposal.request_id)
    if old:
        receipt=_view(old)
        if (receipt.name,receipt.token,receipt.revision,receipt.size_bytes,receipt.policy_revision)!=(proposal.name,proposal.token,proposal.revision,proposal.size_bytes,proposal.expected_policy_revision):raise HTTPException(409,'UUID již patří jiné žádosti.')
        session.commit();return receipt
    setting=policy(session)
    if setting['revision']!=proposal.expected_policy_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    count=session.execute(text("SELECT count(*) total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending FROM agent_backup_cleanup_requests")).mappings().one()
    if count['total']>=MAX_REQUESTS or (count['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    _candidate(proposal)
    session.execute(text("INSERT INTO agent_backup_cleanup_requests(id,name,token,revision,size_bytes,policy_revision,status,created_at) VALUES(:id,:name,:token,:revision,:size,:policy,'pending',:now)"),{'id':proposal.request_id,'name':proposal.name,'token':proposal.token,'revision':proposal.revision,'size':proposal.size_bytes,'policy':setting['revision'],'now':now()})
    if setting['mode']=='direct':return _perform(_row(session,proposal.request_id),session)
    result=_view(_row(session,proposal.request_id));session.commit();return result

def decide(identifier,accept,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    receipt=_view(row)
    if receipt.status in ('removing','completed','uncertain','rejected'):session.commit();return receipt
    setting=policy(session)
    if not accept:
        session.execute(text("UPDATE agent_backup_cleanup_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'id':identifier,'now':now()})
        result=_view(_row(session,identifier));session.commit();return result
    if setting['mode']!='review' or setting['revision']!=receipt.policy_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    _candidate(Proposal(request_id=receipt.id,name=receipt.name,token=receipt.token,revision=receipt.revision,size_bytes=receipt.size_bytes,expected_policy_revision=receipt.policy_revision))
    return _perform(row,session)

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_backup_cleanup_policy LIMIT 2').fetchall()
    rows=db.execute('SELECT * FROM agent_backup_cleanup_requests LIMIT ?',(MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(rows)>MAX_REQUESTS:raise ValueError('Invalid count')
    revision=0
    if settings:
        p=dict(settings[0]);revision=p['revision']
        if p['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or p['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    pending=0
    for row in rows:
        value=_view(row)
        if value.policy_revision>revision:raise ValueError('Invalid policy revision')
        pending+=value.status=='pending'
    if pending>MAX_PENDING:raise ValueError('Too many requests')

def set_policy(mode,expected_revision,session):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0<=expected_revision<2147483647:raise HTTPException(422,'Neplatné pravidlo.')
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=policy(session)
    if old['revision']!=expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=mode:
        if session.execute(text("SELECT 1 FROM agent_backup_cleanup_requests WHERE status='removing' LIMIT 1")).first():raise HTTPException(409,'Úklid právě probíhá.')
        session.execute(text('''INSERT INTO agent_backup_cleanup_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':mode})
        session.execute(text("UPDATE agent_backup_cleanup_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE status='pending'"),{'now':now()})
    result=policy(session);session.commit();return result
