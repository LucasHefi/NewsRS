"""User-controlled requests for one-shot agent OBS video changes.

Approving a request never contacts OBS. The agent must resume it using the
original in-memory preview ticket. A claimed request is never replayed, even
if its process or network connection disappears while communicating with OBS.
"""
from datetime import datetime, timedelta, timezone
import json
import re
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id
from newsrs.obs_video_apply import Target, VideoState

router = APIRouter(prefix='/api/v1/agent-obs-video-reviews', tags=['agent-obs-video-reviews'])
MAX_REQUESTS = 10000
MAX_OPEN = 100
TOKEN = r'^[A-Za-z0-9_-]{43}$'

class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['direct','review']
    expected_revision: int = Field(ge=0,lt=2147483647)

class RequestInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    ticket: str = Field(pattern=TOKEN, min_length=43, max_length=43)
    _id = field_validator('request_id')(canonical_id)

class ResultState(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    outcome: Literal['applied','unchanged','unsupported','output_active','conflict','rejected','mismatch','uncertain']
    profile: str | None = Field(default=None, min_length=1, max_length=500)
    stream_active: bool | None = None
    recording_active: bool | None = None
    supported: bool | None = None
    video: VideoState | None = None
    @model_validator(mode='after')
    def complete(self):
        values=(self.profile,self.stream_active,self.recording_active,self.supported,self.video)
        if self.outcome != 'uncertain' and any(v is None for v in values): raise ValueError('Neúplný výsledek OBS.')
        if self.outcome == 'uncertain' and any(v is not None for v in values): raise ValueError('Neplatný nejistý výsledek OBS.')
        return self

class Review(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    profile_id: str
    profile_revision: int = Field(ge=1,le=1000000)
    target: Target
    obs_profile: str = Field(min_length=1,max_length=500)
    obs_video: VideoState
    policy_revision: int = Field(ge=1,le=2147483647)
    status: Literal['pending','approved','rejected','expired','running','completed','uncertain']
    result: ResultState | None
    created_at: str
    expires_at: str
    started_at: str | None
    resolved_at: str | None
    _ids = field_validator('id','profile_id')(canonical_id)
    @model_validator(mode='after')
    def consistent(self):
        for t in (self.created_at,self.expires_at,self.started_at,self.resolved_at):
            if t is not None and timestamp(t)!=t: raise ValueError('Neplatný čas žádosti.')
        if self.expires_at <= self.created_at: raise ValueError('Neplatná platnost žádosti.')
        if (self.started_at is not None) != (self.status in ('running','completed','uncertain')): raise ValueError('Neplatný začátek žádosti.')
        if self.status in ('pending','approved','running'):
            if self.result is not None or self.resolved_at is not None: raise ValueError('Neplatný stav žádosti.')
        elif self.status in ('rejected','expired','uncertain'):
            if self.result is not None or self.resolved_at is None: raise ValueError('Neplatný stav žádosti.')
        elif self.result is None or self.resolved_at is None: raise ValueError('Neplatný výsledek žádosti.')
        return self

def _now(): return timestamp(datetime.now(timezone.utc).isoformat())
def _id(value):
    try: return canonical_id(value)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None

def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_obs_video_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'direct'}

def _row(session,identifier):
    return session.execute(text('SELECT * FROM agent_obs_video_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()

def _expire(session):
    now=datetime.now(timezone.utc)
    session.execute(text("UPDATE agent_obs_video_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"), {'now':timestamp(now.isoformat())})
    # A claimed action can outlive the agent process. Never retry it; after a
    # conservative timeout expose the outcome as uncertain, even if a stuck
    # OBS call might still finish later.
    session.execute(text("UPDATE agent_obs_video_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),
                    {'now':timestamp(now.isoformat()),'cutoff':timestamp((now-timedelta(seconds=45)).isoformat())})

def _view(row):
    item=dict(row)
    item.pop('ticket_hash')
    item['target']=json.loads(item.pop('target_json'))
    item['obs_video']=json.loads(item.pop('obs_video_json'))
    result=item.pop('result_json')
    item['result']=json.loads(result) if result is not None else None
    return Review.model_validate(item)

def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    row=_row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result

def create(data,session):
    from newsrs import agent_obs_video
    digest=agent_obs_video._hash(data.ticket)
    session.execute(text('BEGIN IMMEDIATE'))
    _expire(session)
    old=_row(session,data.request_id)
    if old:
        if old['ticket_hash'] != digest: raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    with agent_obs_video._guard:
        preview=agent_obs_video._pending.get(digest)
        remaining=preview.deadline-agent_obs_video._now() if preview else 0
    if not preview or remaining <= .001: raise HTTPException(409,'Náhled vypršel nebo již byl použit.')
    if agent_obs_video._profile(session, preview.profile_id, preview.revision) != preview.target:
        raise HTTPException(409,'Profil se změnil; vytvořte nový náhled.')
    setting=policy(session)
    if setting['revision']==0:
        session.execute(text("INSERT INTO agent_obs_video_policy(id,revision,mode) VALUES(1,1,'direct')"))
        setting={'revision':1,'mode':'direct'}
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved') THEN 1 ELSE 0 END) open FROM agent_obs_video_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['open'] or 0)>=MAX_OPEN: raise HTTPException(409,'Seznam žádostí je plný.')
    # Expiry is capped by the preview's monotonic deadline. Wall-clock expiry
    # is also displayed and checked; a clock jump can only make a request fail.
    created=datetime.now(timezone.utc);expires=created+timedelta(seconds=min(remaining,agent_obs_video.TTL))
    session.execute(text('''INSERT INTO agent_obs_video_requests(id,profile_id,profile_revision,ticket_hash,target_json,obs_profile,obs_video_json,policy_revision,status,created_at,expires_at)
        VALUES(:id,:profile,:revision,:digest,:target,:obs_profile,:obs_video,:policy,:status,:created,:expires)'''),
        {'id':data.request_id,'profile':preview.profile_id,'revision':preview.revision,'digest':digest,
         'target':json.dumps(preview.target,sort_keys=True,separators=(',',':')),'obs_profile':preview.obs_profile,
         'obs_video':json.dumps(preview.obs_video,sort_keys=True,separators=(',',':')),'policy':setting['revision'],
         'status':'pending' if setting['mode']=='review' else 'approved','created':timestamp(created.isoformat()),'expires':timestamp(expires.isoformat())})
    result=_view(_row(session,data.request_id));session.commit();return result

def claim(data,session):
    from newsrs import agent_obs_video
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,data.request_id)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['ticket_hash']!=agent_obs_video._hash(data.ticket): raise HTTPException(409,'Náhled neodpovídá žádosti.')
    if row['status'] in ('completed','uncertain','running'):
        result=_view(row);session.commit();return result,False
    setting=policy(session)
    if (row['status']!='approved' or row['policy_revision']!=setting['revision'] or
        row['expires_at']<=_now()): raise HTTPException(409,'Žádost nebyla schválena, vypršela nebo se změnilo pravidlo.')
    # The user's approval is for exactly the persisted preview. Rebind it to
    # the process-local one-shot capability before dispatch; tampering with a
    # saved receipt must never authorize a different target or OBS profile.
    with agent_obs_video._guard:
        preview=agent_obs_video._pending.get(row['ticket_hash'])
        if (preview is None or preview.deadline<=agent_obs_video._now() or
            preview.profile_id!=row['profile_id'] or preview.revision!=row['profile_revision'] or
            preview.target!=json.loads(row['target_json']) or preview.obs_profile!=row['obs_profile'] or
            preview.obs_video!=json.loads(row['obs_video_json'])):
            raise HTTPException(409,'Náhled se změnil nebo vypršel; vytvořte novou žádost.')
    session.execute(text("UPDATE agent_obs_video_requests SET status='running',started_at=:now WHERE id=:id"),{'id':data.request_id,'now':_now()})
    result=_view(_row(session,data.request_id));session.commit();return result,True

def finish(identifier,result,session):
    session.execute(text('BEGIN IMMEDIATE'))
    if result is None:
        session.execute(text("UPDATE agent_obs_video_requests SET status='uncertain',resolved_at=:now WHERE id=:id AND status='running'"),{'id':identifier,'now':_now()})
    else:
        safe=ResultState.model_validate(result).model_dump(mode='json')
        session.execute(text("UPDATE agent_obs_video_requests SET status='completed',result_json=:result,resolved_at=:now WHERE id=:id AND status='running'"),{'id':identifier,'now':_now(),'result':json.dumps(safe,sort_keys=True,separators=(',',':'))})
    outcome=_view(_row(session,identifier));session.commit();return outcome

def validate_backup(db):
    policies=db.execute('SELECT * FROM agent_obs_video_policy LIMIT 2').fetchall()
    rows=db.execute('SELECT * FROM agent_obs_video_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(policies)>1 or len(rows)>MAX_REQUESTS: raise ValueError
    revision=0
    if policies:
        p=dict(policies[0]);revision=p['revision']
        if p['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or p['mode'] not in ('direct','review'): raise ValueError
    if sum(row['status'] in ('pending','approved') for row in rows)>MAX_OPEN: raise ValueError
    for row in rows:
        item=_view(row)
        if item.policy_revision>revision or not re.fullmatch(r'[0-9a-f]{64}',row['ticket_hash']): raise ValueError
        source=db.execute('SELECT config_json FROM stream_profile_revisions WHERE profile_id=? AND sequence=?',(item.profile_id,item.profile_revision)).fetchone()
        if not source: raise ValueError
        config=json.loads(source['config_json'])
        if any(config.get(key)!=value for key,value in item.target.model_dump().items()): raise ValueError
        start=datetime.fromisoformat(item.created_at.replace('Z','+00:00'))
        end=datetime.fromisoformat(item.expires_at.replace('Z','+00:00'))
        if not 0 < (end-start).total_seconds() <= 60: raise ValueError

@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)

@router.put('/settings')
def update_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision: raise HTTPException(409,'Pravidlo se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_obs_video_policy(id,revision,mode) VALUES(1,:revision,:mode)
          ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result

@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','approved','rejected','expired','running','completed','uncertain']='pending',
                  limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    result=[_view(row) for row in session.execute(text('SELECT * FROM agent_obs_video_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
    session.commit();return result

@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return lookup(identifier,session)

@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved': result=_view(row);session.commit();return result
    setting=policy(session)
    if (row['status']!='pending' or setting['mode']!='review' or row['policy_revision']!=setting['revision'] or row['expires_at']<=_now()):
        raise HTTPException(409,'Žádost vypršela nebo se změnilo pravidlo.')
    session.execute(text("UPDATE agent_obs_video_requests SET status='approved' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result

@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'): raise HTTPException(409,'Žádost již byla zahájena.')
    if row['status']!='rejected':
        session.execute(text("UPDATE agent_obs_video_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':_now()})
    result=_view(_row(session,identifier));session.commit();return result
