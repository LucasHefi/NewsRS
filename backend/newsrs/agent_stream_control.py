"""Scoped stream-control previews and durable, user-controlled requests."""
from datetime import datetime,timedelta,timezone
from hashlib import sha256
from hmac import compare_digest, digest
import json
import os
import re
import secrets
import threading
from typing import Literal

from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field,SecretStr,ValidationError,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs import obs_stream_control as obs
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id

router=APIRouter(prefix='/api/v1/agent-stream-control',tags=['agent-stream-control'])
MAX_REQUESTS=10000
MAX_OPEN=100
_key=secrets.token_bytes(32)
_guard=threading.Lock()
_pending={}

class Snapshot(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    profile:str=Field(min_length=1,max_length=500)
    collection:str=Field(min_length=1,max_length=500)
    scene:str|None=Field(max_length=500)
    supported:bool
    destination_checked:bool|None
    active:bool
    reconnecting:bool
    duration_ms:int=Field(ge=0,le=2**63-1)
    output_bytes:int=Field(ge=0,le=2**63-1)

class PreviewInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    action:Literal['start','stop']

class PreviewView(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    action:Literal['start','stop']
    snapshot:Snapshot
    ticket:str|None=Field(default=None,min_length=43,max_length=43,pattern=r'^[A-Za-z0-9_-]{43}$')
    valid_for_seconds:int=Field(ge=0,le=60)
    @model_validator(mode='after')
    def check(self):
        if (self.ticket is None)!=(self.valid_for_seconds==0):raise ValueError('Neplatná platnost náhledu.')
        if self.ticket is not None and (not self.snapshot.supported or
            (self.action=='start' and (self.snapshot.active or self.snapshot.reconnecting or not self.snapshot.destination_checked or self.snapshot.scene is None)) or
            (self.action=='stop' and not self.snapshot.active)):raise ValueError('Neplatný náhled.')
        return self

class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['direct','review']
    expected_revision:int=Field(ge=0,lt=2147483647)

class RequestInput(PreviewInput):
    request_id:str
    ticket:str=Field(min_length=43,max_length=43,pattern=r'^[A-Za-z0-9_-]{43}$')
    _id=field_validator('request_id')(canonical_id)

class ObsStatus(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    active:bool
    reconnecting:bool
    duration_ms:int=Field(ge=0,le=2**63-1)
    output_bytes:int=Field(ge=0,le=2**63-1)

class Result(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    outcome:Literal['observed','pending','uncertain','conflict','unsupported','expired']
    status:ObsStatus|None=None
    @model_validator(mode='after')
    def check(self):
        if (self.status is not None)!=(self.outcome in ('observed','pending')): raise ValueError('Neplatný výsledek OBS.')
        return self

class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    action:Literal['start','stop']
    snapshot:Snapshot
    policy_revision:int=Field(ge=1,le=2147483647)
    status:Literal['pending','approved','rejected','expired','running','completed','uncertain']
    result:Result|None
    created_at:str
    expires_at:str
    started_at:str|None
    resolved_at:str|None
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def check(self):
        for t in (self.created_at,self.expires_at,self.started_at,self.resolved_at):
            if t is not None and timestamp(t)!=t: raise ValueError('Neplatný čas žádosti.')
        if self.expires_at<=self.created_at: raise ValueError('Neplatná platnost žádosti.')
        if (self.started_at is not None)!=(self.status in ('running','completed','uncertain')): raise ValueError('Neplatný začátek žádosti.')
        if self.status in ('pending','approved','running'):
            if self.result is not None or self.resolved_at is not None: raise ValueError('Neplatný stav žádosti.')
        elif self.status in ('rejected','expired','uncertain'):
            if self.result is not None or self.resolved_at is None: raise ValueError('Neplatný stav žádosti.')
        elif self.result is None or self.resolved_at is None: raise ValueError('Neplatný výsledek žádosti.')
        if not self.snapshot.supported or (self.action=='start' and (self.snapshot.active or self.snapshot.reconnecting or not self.snapshot.destination_checked or self.snapshot.scene is None)) or (self.action=='stop' and not self.snapshot.active):
            raise ValueError('Náhled neopravňuje k ovládání.')
        if self.result is not None and self.result.outcome=='observed' and (self.result.status.active != (self.action=='start') or self.result.status.reconnecting):
            raise ValueError('Výsledek neodpovídá požadované akci.')
        return self

def _config():
    raw=os.environ.get('NEWSRS_AGENT_OBS_CONTROL_PORT','');password=os.environ.get('NEWSRS_AGENT_OBS_CONTROL_PASSWORD','')
    if not raw.isascii() or not raw.isdecimal() or len(raw)>5 or not 1<=int(raw)<=65535:
        raise HTTPException(503,'Připojení místního OBS není nastavené.')
    try:
        connection=obs.CheckInput(port=int(raw),password=SecretStr(password))
        fingerprint=digest(_key,(raw+'\0'+password).encode('utf-8'),'sha256')
    except (ValidationError,UnicodeError):raise HTTPException(503,'Připojení místního OBS není nastavené.') from None
    return connection,fingerprint

def _grant():
    value=os.environ.get('NEWSRS_AGENT_OBS_STREAM_PREVIEW_TOKEN','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',value,flags=re.ASCII): raise HTTPException(409,'Oprávnění k náhledu se změnilo.')
    return digest(_key,b'preview\0'+value.encode('ascii'),'sha256')

def _hash(ticket):return sha256(ticket.encode('ascii')).hexdigest()
def _now():return timestamp(datetime.now(timezone.utc).isoformat())
def _id(value):
    try:return canonical_id(value)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None

def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_stream_control_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}

def _row(session,identifier):return session.execute(text('SELECT * FROM agent_stream_control_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()

def _expire(session):
    now=datetime.now(timezone.utc);stamp=timestamp(now.isoformat())
    session.execute(text("UPDATE agent_stream_control_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':stamp})
    session.execute(text("UPDATE agent_stream_control_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':stamp,'cutoff':timestamp((now-timedelta(seconds=45)).isoformat())})

def _view(row):
    result=dict(row);result.pop('ticket_hash');result['snapshot']=json.loads(result.pop('snapshot_json'))
    encoded=result.pop('result_json');result['result']=json.loads(encoded) if encoded is not None else None
    return Review.model_validate(result)

def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result

async def preview(data,request,response):
    connection,credentials=_config();grant=_grant()
    presented=request.headers.get('authorization','').partition(' ')[2]
    try:presented=digest(_key,b'preview\0'+presented.encode('ascii'),'sha256')
    except UnicodeError:raise HTTPException(409,'Oprávnění k náhledu se změnilo.') from None
    if not compare_digest(grant,presented):raise HTTPException(409,'Oprávnění k náhledu se změnilo.')
    value=await obs.preview(obs.PreviewInput(port=connection.port,password=connection.password,action=data.action),request,response)
    current,current_credentials=_config()
    if not compare_digest(credentials,current_credentials) or not compare_digest(grant,_grant()):
        raise HTTPException(409,'Připojení nebo oprávnění se změnilo; vytvořte nový náhled.')
    ticket=value.pop('ticket',None);ttl=value.pop('expires_in_seconds',0)
    value.pop('outcome',None)
    snapshot=Snapshot.model_validate(value)
    if ticket:
        with _guard:
            now=obs._now()
            for key in [key for key,item in _pending.items() if item['deadline']<=now]:del _pending[key]
            if len(_pending)>=100:raise HTTPException(503,'Příliš mnoho otevřených náhledů.')
            _pending[_hash(ticket)]={'deadline':now+ttl,'action':data.action,'snapshot':snapshot.model_dump(),
                                    'credentials':credentials,'grant':grant,'port':current.port}
    return {'action':data.action,'snapshot':snapshot,'ticket':ticket,'valid_for_seconds':ttl}

def create(data,session):
    hashed=_hash(data.ticket);session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=_row(session,data.request_id)
    if old:
        if (old['ticket_hash'],old['action'])!=(hashed,data.action):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    with _guard:
        preview=_pending.get(hashed);remaining=preview['deadline']-obs._now() if preview else 0
    if not preview or remaining<=.001 or preview['action']!=data.action:raise HTTPException(409,'Náhled vypršel nebo se změnil.')
    _,credentials=_config()
    if not compare_digest(preview['credentials'],credentials) or not compare_digest(preview['grant'],_grant()):raise HTTPException(409,'Připojení nebo oprávnění se změnilo.')
    setting=policy(session)
    if setting['revision']==0:
        session.execute(text("INSERT INTO agent_stream_control_policy(id,revision,mode) VALUES(1,1,'review')"));setting={'revision':1,'mode':'review'}
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved') THEN 1 ELSE 0 END) open FROM agent_stream_control_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['open'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    created=datetime.now(timezone.utc);expires=created+timedelta(seconds=min(remaining,60))
    session.execute(text('''INSERT INTO agent_stream_control_requests(id,action,ticket_hash,snapshot_json,policy_revision,status,created_at,expires_at)
        VALUES(:id,:action,:hash,:snapshot,:policy,:status,:created,:expires)'''),{'id':data.request_id,'action':data.action,'hash':hashed,
        'snapshot':json.dumps(preview['snapshot'],sort_keys=True,separators=(',',':')),'policy':setting['revision'],
        'status':'pending' if setting['mode']=='review' else 'approved','created':timestamp(created.isoformat()),'expires':timestamp(expires.isoformat())})
    result=_view(_row(session,data.request_id));session.commit();return result

def claim(data,session):
    hashed=_hash(data.ticket);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,data.request_id)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if (row['ticket_hash'],row['action'])!=(hashed,data.action):raise HTTPException(409,'Náhled neodpovídá žádosti.')
    if row['status'] in ('running','completed','uncertain'):
        result=_view(row);session.commit();return result,False
    setting=policy(session)
    if row['status']!='approved' or row['policy_revision']!=setting['revision'] or row['expires_at']<=_now():
        raise HTTPException(409,'Žádost nebyla schválena, vypršela nebo se změnilo pravidlo.')
    with _guard:
        preview=_pending.get(hashed)
        if (preview is None or preview['deadline']<=obs._now() or preview['action']!=row['action'] or
            preview['snapshot']!=json.loads(row['snapshot_json'])):raise HTTPException(409,'Náhled se změnil nebo vypršel.')
    _,credentials=_config()
    if not compare_digest(preview['credentials'],credentials) or not compare_digest(preview['grant'],_grant()):raise HTTPException(409,'Připojení nebo oprávnění se změnilo.')
    session.execute(text("UPDATE agent_stream_control_requests SET status='running',started_at=:now WHERE id=:id"),{'id':data.request_id,'now':_now()})
    result=_view(_row(session,data.request_id));session.commit();return result,True

async def execute(data,request,response):
    with _guard:preview=_pending.pop(_hash(data.ticket),None)
    if preview is None or preview['deadline']<=obs._now() or preview['action']!=data.action:raise HTTPException(409,'Náhled vypršel nebo již byl použit.')
    connection,credentials=_config()
    if not compare_digest(preview['credentials'],credentials) or not compare_digest(preview['grant'],_grant()):raise HTTPException(409,'Připojení nebo oprávnění se změnilo.')
    return await obs.execute(obs.ControlInput(port=connection.port,password=connection.password,action=data.action,ticket=data.ticket,confirmed=True),request,response)

def finish(identifier,result,session):
    session.execute(text('BEGIN IMMEDIATE'))
    if result is None:session.execute(text("UPDATE agent_stream_control_requests SET status='uncertain',resolved_at=:now WHERE id=:id AND status='running'"),{'id':identifier,'now':_now()})
    else:
        safe=Result.model_validate(result).model_dump(mode='json')
        session.execute(text("UPDATE agent_stream_control_requests SET status='completed',result_json=:result,resolved_at=:now WHERE id=:id AND status='running'"),{'id':identifier,'now':_now(),'result':json.dumps(safe,sort_keys=True,separators=(',',':'))})
    result=_view(_row(session,identifier));session.commit();return result

def validate_backup(db):
    policies=db.execute('SELECT * FROM agent_stream_control_policy LIMIT 2').fetchall();rows=db.execute('SELECT * FROM agent_stream_control_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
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
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_stream_control_policy(id,revision,mode) VALUES(1,:revision,:mode)
          ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','approved','rejected','expired','running','completed','uncertain']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    result=[_view(row) for row in session.execute(text('SELECT * FROM agent_stream_control_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
    session.commit();return result
@router.get('/requests/{identifier}',response_model=Review)
def local_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    _id(identifier);response.headers['Cache-Control']='private, no-store'
    row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    return _view(row)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved':result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or row['policy_revision']!=setting['revision'] or row['expires_at']<=_now():raise HTTPException(409,'Žádost vypršela nebo se změnilo pravidlo.')
    session.execute(text("UPDATE agent_stream_control_requests SET status='approved' WHERE id=:id"),{'id':identifier});result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla zahájena.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_stream_control_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':_now()})
    result=_view(_row(session,identifier));session.commit();return result
