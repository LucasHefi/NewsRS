"""Durable, separately reviewed proposals for the locally owned HLS bridge.

The execution transport is deliberately separate: these functions persist a
one-shot claim before the caller sends a command to the UI process.
"""
import json,re,time
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from newsrs import agent_hls_status
from newsrs.music_styles import canonical_id
from newsrs.obs_hls_runtime import StartInput

Action=Literal['start','stop','skip','effect-bypass']
TTL=300
UNCERTAIN=90
MAX_REQUESTS=10000
MAX_OPEN=100

class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    action:Action
    epoch:str=Field(pattern=r'^[0-9a-f]{32}$',min_length=32,max_length=32)
    start:StartInput|None=None
    playback_id:str|None=Field(default=None,pattern=r'^[0-9a-f]{32}$',min_length=32,max_length=32)
    session_id:str|None=Field(default=None,pattern=r'^[0-9a-f]{32}$',min_length=32,max_length=32)
    bypassed:bool|None=None
    _id=field_validator('request_id')(canonical_id)
    @model_validator(mode='after')
    def shape(self):
        if (self.start is not None)!=(self.action=='start') or (self.playback_id is not None)!=(self.action=='skip') or (self.session_id is not None)!=(self.action=='effect-bypass') or (self.bypassed is not None)!=(self.action=='effect-bypass'):raise ValueError('Neplatné parametry akce.')
        if self.start is not None and (not self.start.allow_local_clients or (self.start.live_vst3 is not None and not self.start.live_vst3.confirmed)):raise ValueError('Spuštění nebo efekt nebyl potvrzen.')
        return self

class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    proposal:Proposal
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','approved','running','executing','completed','uncertain','expired','rejected']
    result:Literal['applied','changed','unavailable']|None
    created_at:float=Field(ge=0,allow_inf_nan=False)
    expires_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False)
    resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    @model_validator(mode='after')
    def shape(self):
        if self.expires_at-self.created_at!=TTL:raise ValueError('Invalid expiry')
        if (self.started_at is not None)!=(self.status in ('running','executing','completed','uncertain')):raise ValueError('Invalid start')
        if (self.resolved_at is not None)!=(self.status in ('completed','uncertain','expired','rejected')):raise ValueError('Invalid resolution')
        if (self.result is not None)!=(self.status=='completed'):raise ValueError('Invalid result')
        if self.started_at is not None and self.started_at<self.created_at:raise ValueError('Invalid start time')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Invalid resolution time')
        return self

def _canonical(data):return json.dumps(data.model_dump(mode='json'),sort_keys=True,separators=(',',':'),ensure_ascii=True)
def _view(row):
    return Review(proposal=Proposal.model_validate_json(row['input_json']),policy_revision=row['policy_revision'],status=row['status'],result=row['result'],created_at=row['created_at'],expires_at=row['expires_at'],started_at=row['started_at'],resolved_at=row['resolved_at'])
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_hls_control_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _id(identifier):
    try:return canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None

def policy(session,action):
    if action not in ('start','stop','skip','effect-bypass'):raise HTTPException(422,'Neplatná akce.')
    row=session.execute(text('SELECT revision,mode FROM agent_hls_control_policy WHERE action=:action'),{'action':action}).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}

def expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_hls_control_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':now})
    changed=session.execute(text("UPDATE agent_hls_control_requests SET status='uncertain',resolved_at=:now WHERE status IN ('running','executing') AND started_at<=:cutoff"),{'now':now,'cutoff':now-UNCERTAIN}).rowcount
    if changed:session.execute(text("UPDATE agent_hls_control_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved')"),{'now':now})

def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result

def _check(data):
    sample=agent_hls_status.context()
    if sample.epoch!=data.epoch or sample.status!=('stopped' if data.action=='start' else 'running'):raise HTTPException(409,'Zvukový most se změnil.')
    if data.action=='skip':
        current=agent_hls_status.control()
        if current.bridge.epoch!=data.epoch or current.observation.state!='playing' or current.observation.playback_id!=data.playback_id or current.observation.skip_pending:raise HTTPException(409,'Přehrávání se změnilo.')
    if data.action=='effect-bypass':
        current=agent_hls_status.effect_control()
        if current.bridge.epoch!=data.epoch or current.observation.state!='active' or current.observation.session_id!=data.session_id or current.observation.pending:raise HTTPException(409,'Efekt se změnil.')
    return agent_hls_status._dataset_tag()

def submit(data,session):
    encoded=_canonical(data);session.execute(text('BEGIN IMMEDIATE'));expire(session);old=_row(session,data.request_id)
    if old:
        if old['input_json']!=encoded:raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','running','executing') THEN 1 ELSE 0 END) opened FROM agent_hls_control_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['opened'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    dataset=_check(data);setting=policy(session,data.action);now=time.time()
    session.execute(text('''INSERT INTO agent_hls_control_requests(id,action,input_json,dataset_tag,policy_revision,status,created_at,expires_at)
        VALUES(:id,:action,:input,:dataset,:policy,:status,:now,:expires)'''),{'id':data.request_id,'action':data.action,'input':encoded,'dataset':dataset,'policy':setting['revision'],'status':'approved' if setting['mode']=='direct' else 'pending','now':now,'expires':now+TTL})
    result=_view(_row(session,data.request_id));session.commit();return result

def claim(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] in ('running','executing','completed','uncertain'):
        result=_view(row);session.commit();return result,False
    setting=policy(session,row['action'])
    if row['status']!='approved' or setting['revision']!=row['policy_revision']:raise HTTPException(409,'Žádost není schválena nebo se změnilo pravidlo.')
    if session.execute(text("SELECT 1 FROM agent_hls_control_requests WHERE status IN ('running','executing') LIMIT 1")).first():raise HTTPException(409,'Jiný příkaz mostu se právě provádí.')
    if _check(_view(row).proposal)!=row['dataset_tag']:raise HTTPException(409,'Datová složka se změnila.')
    session.execute(text("UPDATE agent_hls_control_requests SET status='running',started_at=:now WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result,True

def take(identifier,session):
    """Atomically grant the UI process one attempt; never issue it twice."""
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']!='running':
        result=_view(row);session.commit();return result,None
    session.execute(text("UPDATE agent_hls_control_requests SET status='executing' WHERE id=:id AND status='running'"),{'id':identifier})
    result=_view(_row(session,identifier));dataset=row['dataset_tag'];session.commit();return result,dataset

def finish(identifier,result,session):
    if result not in ('applied','changed','unavailable',None):raise ValueError('Invalid result')
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'))
    session.execute(text("UPDATE agent_hls_control_requests SET status=:status,result=:result,resolved_at=:now WHERE id=:id AND status='executing'"),{'id':identifier,'status':'uncertain' if result is None else 'completed','result':result,'now':time.time()})
    row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    view=_view(row);session.commit();return view

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_hls_control_policy LIMIT 5').fetchall();rows=db.execute('SELECT * FROM agent_hls_control_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>4 or len(rows)>MAX_REQUESTS:raise ValueError('Too many requests')
    policies={}
    for row in settings:
        value=dict(row)
        if value['action'] not in ('start','stop','skip','effect-bypass') or type(value['revision']) is not int or not 1<=value['revision']<=2147483647 or value['mode'] not in ('direct','review'):raise ValueError('Invalid policy')
        policies[value['action']]=value['revision']
    if sum(row['status'] in ('pending','approved','running','executing') for row in rows)>MAX_OPEN or sum(row['status'] in ('running','executing') for row in rows)>1:raise ValueError('Too many open requests')
    for row in rows:
        value=_view(row)
        if value.proposal.request_id!=row['id'] or value.proposal.action!=row['action'] or _canonical(value.proposal)!=row['input_json'] or value.policy_revision>policies.get(row['action'],0) or not re.fullmatch(r'[0-9a-f]{64}',row['dataset_tag']):raise ValueError('Invalid request')

def set_policy(action,mode,expected_revision,session):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0<=expected_revision<2147483647:raise HTTPException(422,'Neplatné pravidlo.')
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session,action)
    if old['revision']!=expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=mode:
        session.execute(text('''INSERT INTO agent_hls_control_policy(action,revision,mode) VALUES(:action,:revision,:mode)
            ON CONFLICT(action) DO UPDATE SET revision=:revision,mode=:mode'''),{'action':action,'revision':old['revision']+1,'mode':mode})
        session.execute(text("UPDATE agent_hls_control_requests SET status='expired',resolved_at=:now WHERE action=:action AND status IN ('pending','approved')"),{'action':action,'now':time.time()})
    result=policy(session,action);session.commit();return result

def accept(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved':result=_view(row);session.commit();return result
    setting=policy(session,row['action'])
    if row['status']!='pending' or setting['mode']!='review' or setting['revision']!=row['policy_revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnilo.')
    if _check(_view(row).proposal)!=row['dataset_tag']:raise HTTPException(409,'Datová složka se změnila.')
    session.execute(text("UPDATE agent_hls_control_requests SET status='approved' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result

def reject(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla zahájena.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_hls_control_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result

# Ordinary UI endpoints for review and one-time dispatch into the bridge owner.
from fastapi import APIRouter,Depends,Query,Request,Response
from sqlalchemy.orm import Session
from newsrs.feeds import session_for_request
from newsrs.obs_hls_runtime import local_only,manager

router=APIRouter(prefix='/api/v1/agent-hls-control',tags=['agent-hls-control'])
class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)

@router.get('/settings/{action}')
def read_settings(action:Action,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session,action)

@router.put('/settings/{action}')
def write_settings(action:Action,data:PolicyInput,session:Session=Depends(session_for_request)):
    return set_policy(action,data.mode,data.expected_revision,session)

@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','approved','running','executing','completed','uncertain','expired','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));expire(session)
    result=[_view(row) for row in session.execute(text('SELECT * FROM agent_hls_control_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
    session.commit();return result

@router.get('/requests/{identifier}',response_model=Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)

@router.post('/requests/{identifier}/accept',response_model=Review)
def accept_request(identifier:str,session:Session=Depends(session_for_request)):
    return accept(identifier,session)

@router.post('/requests/{identifier}/reject',response_model=Review)
def reject_request(identifier:str,session:Session=Depends(session_for_request)):
    return reject(identifier,session)

@router.post('/requests/{identifier}/dispatch',response_model=Review)
def dispatch_request(identifier:str,request:Request,response:Response,session:Session=Depends(session_for_request)):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    review,dataset=take(identifier,session)
    if dataset is None:return review
    proposal=review.proposal
    try:
        raw=manager.agent_apply_if_current(epoch=proposal.epoch,dataset_tag=dataset,action=proposal.action,start=proposal.start,
            playback_id=proposal.playback_id,session_id=proposal.session_id,bypassed=proposal.bypassed,deadline=review.started_at+UNCERTAIN)
        if proposal.action=='start':result='applied' if raw.get('status')=='running' else None
        elif proposal.action=='stop':result='applied' if raw.get('status')=='stopped' else None
        elif raw.get('state') in ('accepted','unchanged'):result='applied'
        elif raw.get('state')=='changed':result='changed'
        else:result=None
    except Exception:
        # After dispatch even an error can follow a side effect; never retry it.
        result=None
    return finish(identifier,result,session)

class Execution(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    action:Action
    _id=field_validator('request_id')(canonical_id)

def execute(data,session):
    """Claim once, dispatch without credentials, and read the durable result."""
    import httpx
    from newsrs.agent_local_m3u import ui_port
    existing=lookup(data.request_id,session)
    if existing.proposal.action!=data.action:raise HTTPException(409,'Akce neodpovídá žádosti.')
    receipt,claimed=claim(data.request_id,session)
    if not claimed:return receipt
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,timeout=httpx.Timeout(50,connect=2)) as client:
            with client.stream('POST',f'/api/v1/agent-hls-control/requests/{data.request_id}/dispatch',headers={'Accept-Encoding':'identity'}) as response:
                # The database is authoritative, including after an invalid or
                # interrupted response; do not retry this dispatch.
                pass
    except (httpx.HTTPError,ValueError,OSError):
        pass
    return lookup(data.request_id,session)
