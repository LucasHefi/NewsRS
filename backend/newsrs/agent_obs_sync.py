"""Scoped, recoverable requests for OBS VLC playlist synchronization."""
from datetime import datetime,timedelta,timezone
from hashlib import sha256
from hmac import compare_digest,digest
import json
import os
import re
import secrets
import threading
import time
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field,SecretStr,ValidationError,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs import obs_playlist_sync as obs
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id
from newsrs.obs_status import MESSAGES,ObsProblem

router=APIRouter(prefix='/api/v1/agent-obs-sync',tags=['agent-obs-sync'])
MAX_REQUESTS=10000
MAX_OPEN=100
_key=secrets.token_bytes(32)
_guard=threading.Lock()
_pending={}

class Intent(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    input_name:str=Field(min_length=44,max_length=44)
    audio_port:int=Field(ge=1,le=65535)
    @field_validator('input_name')
    @classmethod
    def name(cls,value):
        if not obs._NAME.fullmatch(value):raise ValueError('Neplatný zdroj NewsRS.')
        return value

class Snapshot(Intent):
    input_uuid:str
    playlist_revision:int=Field(ge=0,le=2147483647)
    previous_count:int=Field(ge=1,le=1000)
    new_count:int=Field(ge=1,le=1000)
    _id=field_validator('input_uuid')(canonical_id)

class PreviewView(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    outcome:Literal['ready','not_found','unsupported','unrecognized_settings','active','changed']
    intent:Intent
    snapshot:Snapshot|None
    ticket:str|None=Field(default=None,min_length=43,max_length=43,pattern=r'^[A-Za-z0-9_-]{43}$')
    valid_for_seconds:int=Field(ge=0,le=60)
    @model_validator(mode='after')
    def check(self):
        if (self.outcome=='ready')!=(self.snapshot is not None and self.ticket is not None and self.valid_for_seconds>0):raise ValueError('Neplatný náhled.')
        if self.outcome!='ready' and (self.snapshot is not None or self.ticket is not None or self.valid_for_seconds!=0):raise ValueError('Neplatný náhled.')
        if self.snapshot and (self.snapshot.input_name,self.snapshot.audio_port)!=(self.intent.input_name,self.intent.audio_port):raise ValueError('Náhled neodpovídá zadání.')
        return self

class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['direct','review']
    expected_revision:int=Field(ge=0,lt=2147483647)

class RequestInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    ticket:str=Field(min_length=43,max_length=43,pattern=r'^[A-Za-z0-9_-]{43}$')
    _id=field_validator('request_id')(canonical_id)

class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    snapshot:Snapshot
    policy_revision:int=Field(ge=1,le=2147483647)
    status:Literal['pending','approved','rejected','expired','running','completed','uncertain']
    result:Literal['applied','not_found','unsupported','changed','unrecognized_settings','active','rejected','unknown']|None
    created_at:str
    expires_at:str
    started_at:str|None
    resolved_at:str|None
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def check(self):
        for t in (self.created_at,self.expires_at,self.started_at,self.resolved_at):
            if t is not None and timestamp(t)!=t:raise ValueError('Neplatný čas žádosti.')
        if self.expires_at<=self.created_at:raise ValueError('Neplatná platnost žádosti.')
        if (self.started_at is not None)!=(self.status in ('running','completed','uncertain')):raise ValueError('Neplatný začátek žádosti.')
        if self.status in ('pending','approved','running'):
            if self.result is not None or self.resolved_at is not None:raise ValueError('Neplatný stav žádosti.')
        elif self.status in ('rejected','expired','uncertain'):
            if self.result is not None or self.resolved_at is None:raise ValueError('Neplatný stav žádosti.')
        elif self.result is None or self.resolved_at is None:raise ValueError('Neplatný výsledek žádosti.')
        return self

def _config():
    raw=os.environ.get('NEWSRS_AGENT_OBS_SYNC_PORT','');password=os.environ.get('NEWSRS_AGENT_OBS_SYNC_PASSWORD','')
    if not raw.isascii() or not raw.isdecimal() or len(raw)>5 or not 1<=int(raw)<=65535:raise HTTPException(503,'Připojení místního OBS není nastavené.')
    try:
        connection=obs.CheckInput(port=int(raw),password=SecretStr(password))
        fingerprint=digest(_key,(raw+'\0'+password).encode('utf-8'),'sha256')
    except (ValidationError,UnicodeError):raise HTTPException(503,'Připojení místního OBS není nastavené.') from None
    return connection,fingerprint

def _grant():
    value=os.environ.get('NEWSRS_AGENT_OBS_SYNC_PREVIEW_TOKEN','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',value,flags=re.ASCII):raise HTTPException(409,'Oprávnění k náhledu se změnilo.')
    return digest(_key,b'preview\0'+value.encode('ascii'),'sha256')
def _hash(ticket):return sha256(ticket.encode('ascii')).hexdigest()
def _now():return timestamp(datetime.now(timezone.utc).isoformat())
def _id(value):
    try:return canonical_id(value)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None

def _playlist(session):
    session.execute(text('BEGIN'))
    try:return obs.playlist_snapshot(session)
    finally:session.rollback()

def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_obs_sync_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_obs_sync_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _expire(session):
    now=datetime.now(timezone.utc);stamp=timestamp(now.isoformat())
    session.execute(text("UPDATE agent_obs_sync_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':stamp})
    session.execute(text("UPDATE agent_obs_sync_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':stamp,'cutoff':timestamp((now-timedelta(seconds=45)).isoformat())})
def _view(row):
    value=dict(row);value.pop('ticket_hash');value['snapshot']=json.loads(value.pop('snapshot_json'))
    return Review.model_validate(value)
def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result

async def _run(data,playlist,session):
    try:return await obs._sync(data,playlist,session)
    except ObsProblem as error:raise HTTPException(409 if error.code=='authentication_required' else 502,MESSAGES[error.code],headers={'Cache-Control':'no-store'}) from None

async def preview(data,request,response,session):
    connection,credentials=_config();grant=_grant();presented=request.headers.get('authorization','').partition(' ')[2]
    try:presented=digest(_key,b'preview\0'+presented.encode('ascii'),'sha256')
    except UnicodeError:raise HTTPException(409,'Oprávnění k náhledu se změnilo.') from None
    if not compare_digest(grant,presented):raise HTTPException(409,'Oprávnění k náhledu se změnilo.')
    playlist=_playlist(session)
    raw=await _run(obs.SyncInput(port=connection.port,password=connection.password,**data.model_dump(),phase='inspect'),playlist,session)
    _,current_credentials=_config()
    if not compare_digest(credentials,current_credentials) or not compare_digest(grant,_grant()):raise HTTPException(409,'Připojení nebo oprávnění se změnilo.')
    if raw['outcome']!='ready':return PreviewView(outcome=raw['outcome'],intent=data,snapshot=None,ticket=None,valid_for_seconds=0)
    if _playlist(session)!=playlist:raise HTTPException(409,'Playlist se změnil; vytvořte nový náhled.')
    snapshot=Snapshot(**data.model_dump(),input_uuid=raw['input_uuid'],playlist_revision=raw['playlist_revision'],previous_count=raw['previous_count'],new_count=raw['new_count'])
    with _guard:
        now=time.monotonic()
        for key in [key for key,item in _pending.items() if item['deadline']<=now]:del _pending[key]
        if len(_pending)>=100:raise HTTPException(503,'Příliš mnoho otevřených náhledů.')
        ticket=secrets.token_urlsafe(32)
        _pending[_hash(ticket)]={'deadline':now+60,'snapshot':snapshot.model_dump(),'playlist':playlist,'settings_hash':raw['settings_hash'],'credentials':credentials,'grant':grant}
    return PreviewView(outcome='ready',intent=data,snapshot=snapshot,ticket=ticket,valid_for_seconds=60)

def create(data,session):
    hashed=_hash(data.ticket);session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=_row(session,data.request_id)
    if old:
        if old['ticket_hash']!=hashed:raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    with _guard:
        item=_pending.get(hashed);remaining=item['deadline']-time.monotonic() if item else 0
    if not item or remaining<=.001:raise HTTPException(409,'Náhled vypršel nebo se změnil.')
    _,credentials=_config()
    if not compare_digest(item['credentials'],credentials) or not compare_digest(item['grant'],_grant()):raise HTTPException(409,'Připojení nebo oprávnění se změnilo.')
    setting=policy(session)
    if setting['revision']==0:
        session.execute(text("INSERT INTO agent_obs_sync_policy(id,revision,mode) VALUES(1,1,'review')"));setting={'revision':1,'mode':'review'}
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved') THEN 1 ELSE 0 END) open FROM agent_obs_sync_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['open'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    now=datetime.now(timezone.utc);end=now+timedelta(seconds=min(remaining,60))
    session.execute(text('''INSERT INTO agent_obs_sync_requests(id,ticket_hash,snapshot_json,policy_revision,status,created_at,expires_at)
        VALUES(:id,:hash,:snapshot,:policy,:status,:created,:expires)'''),{'id':data.request_id,'hash':hashed,'snapshot':json.dumps(item['snapshot'],sort_keys=True,separators=(',',':')),
        'policy':setting['revision'],'status':'pending' if setting['mode']=='review' else 'approved','created':timestamp(now.isoformat()),'expires':timestamp(end.isoformat())})
    result=_view(_row(session,data.request_id));session.commit();return result

def claim(data,session):
    hashed=_hash(data.ticket);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,data.request_id)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['ticket_hash']!=hashed:raise HTTPException(409,'Náhled neodpovídá žádosti.')
    if row['status'] in ('running','completed','uncertain'):
        result=_view(row);session.commit();return result,False
    setting=policy(session)
    if row['status']!='approved' or row['policy_revision']!=setting['revision'] or row['expires_at']<=_now():raise HTTPException(409,'Žádost nebyla schválena, vypršela nebo se změnilo pravidlo.')
    with _guard:
        item=_pending.get(hashed)
        if item is None or item['deadline']<=time.monotonic() or item['snapshot']!=json.loads(row['snapshot_json']):raise HTTPException(409,'Náhled se změnil nebo vypršel.')
    _,credentials=_config()
    if not compare_digest(item['credentials'],credentials) or not compare_digest(item['grant'],_grant()):raise HTTPException(409,'Připojení nebo oprávnění se změnilo.')
    session.execute(text("UPDATE agent_obs_sync_requests SET status='running',started_at=:now WHERE id=:id"),{'id':data.request_id,'now':_now()});result=_view(_row(session,data.request_id));session.commit();return result,True

async def execute(data,session):
    with _guard:item=_pending.pop(_hash(data.ticket),None)
    if item is None or item['deadline']<=time.monotonic():raise HTTPException(409,'Náhled vypršel nebo již byl použit.')
    connection,credentials=_config()
    if not compare_digest(item['credentials'],credentials) or not compare_digest(item['grant'],_grant()):raise HTTPException(409,'Připojení nebo oprávnění se změnilo.')
    try:playlist=_playlist(session)
    except HTTPException:return {'outcome':'changed'}
    if playlist!=item['playlist']:return {'outcome':'changed'}
    s=Snapshot.model_validate(item['snapshot'])
    return await _run(obs.SyncInput(port=connection.port,password=connection.password,input_name=s.input_name,audio_port=s.audio_port,phase='apply',
        expected_input_uuid=s.input_uuid,expected_settings_hash=item['settings_hash'],expected_playlist_revision=s.playlist_revision),playlist,session)

def finish(identifier,result,session):
    session.execute(text('BEGIN IMMEDIATE'))
    if result is None:session.execute(text("UPDATE agent_obs_sync_requests SET status='uncertain',resolved_at=:now WHERE id=:id AND status='running'"),{'id':identifier,'now':_now()})
    else:
        value=result.get('outcome')
        if value not in ('applied','not_found','unsupported','changed','unrecognized_settings','active','rejected','unknown'):raise ValueError('Neplatný výsledek OBS.')
        session.execute(text("UPDATE agent_obs_sync_requests SET status='completed',result=:result,resolved_at=:now WHERE id=:id AND status='running'"),{'id':identifier,'now':_now(),'result':value})
    result=_view(_row(session,identifier));session.commit();return result

def validate_backup(db):
    policies=db.execute('SELECT * FROM agent_obs_sync_policy LIMIT 2').fetchall();rows=db.execute('SELECT * FROM agent_obs_sync_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(policies)>1 or len(rows)>MAX_REQUESTS:raise ValueError
    revision=0
    if policies:
        p=dict(policies[0]);revision=p['revision']
        if p['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or p['mode'] not in ('direct','review'):raise ValueError
    if sum(row['status'] in ('pending','approved') for row in rows)>MAX_OPEN:raise ValueError
    for row in rows:
        item=_view(row)
        if item.policy_revision>revision or not re.fullmatch(r'[0-9a-f]{64}',row['ticket_hash']):raise ValueError
        start=datetime.fromisoformat(item.created_at.replace('Z','+00:00'));end=datetime.fromisoformat(item.expires_at.replace('Z','+00:00'))
        if not 0<(end-start).total_seconds()<=60:raise ValueError

@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def update_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:session.execute(text('''INSERT INTO agent_obs_sync_policy(id,revision,mode) VALUES(1,:revision,:mode)
        ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','approved','rejected','expired','running','completed','uncertain']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    result=[_view(row) for row in session.execute(text('SELECT * FROM agent_obs_sync_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()];session.commit();return result
@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved':result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or row['policy_revision']!=setting['revision'] or row['expires_at']<=_now():raise HTTPException(409,'Žádost vypršela nebo se změnilo pravidlo.')
    session.execute(text("UPDATE agent_obs_sync_requests SET status='approved' WHERE id=:id"),{'id':identifier});result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla zahájena.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_obs_sync_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':_now()})
    result=_view(_row(session,identifier));session.commit();return result
