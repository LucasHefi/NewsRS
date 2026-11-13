"""Reviewable, one-shot launch of one identified music job."""
from hashlib import sha256
import os,subprocess,sys,time
from pathlib import Path
from threading import Thread
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import func,select,text
from sqlalchemy.orm import Session
from newsrs import music_api,acestep_worker
from newsrs.feeds import session_for_request
from newsrs.model_catalog import MODEL_IDS
from newsrs.models import GenerationJob,GenerationJobEvent,MusicModelPreference
from newsrs.music_styles import canonical_id

router=APIRouter(prefix='/api/v1/agent-music-start',tags=['agent-music-start'])
TTL=1800
DISPATCH_TIMEOUT=120
CLAIM_WINDOW=300
MAX_REQUESTS=10000
MAX_PENDING=100
Model=Literal['yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k','acestep-v15-turbo']
class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    job_id:str
    status:Literal['queued','running','cancel_requested','interrupted','failed','cancelled','succeeded']
    sequence:int=Field(ge=1,lt=2147483647)
    model:Model
    preference_revision:int|None=Field(ge=0,lt=2147483647)
    ace_root_tag:str|None=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)
    worker_mode:Literal['local','external']
    generation_available:bool
    runtime_detected:bool
    license_acknowledged:bool
    _id=field_validator('job_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if self.model in MODEL_IDS and (self.preference_revision is None or self.ace_root_tag is not None):raise ValueError('Invalid YuE2 source')
        if self.model==acestep_worker.MODEL_ID and (self.preference_revision is not None or self.runtime_detected!=(self.ace_root_tag is not None)):raise ValueError('Invalid ACE source')
        return self
class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    job_id:str
    expected_sequence:int=Field(ge=1,lt=2147483647)
    model:Model
    preference_revision:int|None=Field(ge=0,lt=2147483647)
    ace_root_tag:str|None=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)
    _ids=field_validator('request_id','job_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if self.model in MODEL_IDS and (self.preference_revision is None or self.ace_root_tag is not None):raise ValueError('Invalid YuE2 source')
        if self.model==acestep_worker.MODEL_ID and (self.preference_revision is not None or self.ace_root_tag is None):raise ValueError('Invalid ACE source')
        return self
class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    job_id:str
    expected_sequence:int=Field(ge=1,lt=2147483647)
    model:Model
    preference_revision:int|None=Field(ge=0,lt=2147483647)
    ace_root_tag:str|None=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)
    policy_revision:int=Field(ge=0,lt=2147483647)
    status:Literal['pending','approved','dispatching','launched','failed','uncertain','expired','rejected']
    created_at:float=Field(ge=0,allow_inf_nan=False)
    expires_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False)
    resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    deadline:float|None=Field(ge=0,allow_inf_nan=False)
    _ids=field_validator('id','job_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        Proposal(request_id=self.id,job_id=self.job_id,expected_sequence=self.expected_sequence,model=self.model,preference_revision=self.preference_revision,ace_root_tag=self.ace_root_tag)
        if self.expires_at-self.created_at!=TTL:raise ValueError('Invalid expiry')
        if (self.started_at is not None)!=(self.status in ('dispatching','launched','failed','uncertain')) or (self.deadline is not None)!=(self.started_at is not None):raise ValueError('Invalid launch')
        if (self.resolved_at is not None)!=(self.status in ('launched','failed','uncertain','expired','rejected')):raise ValueError('Invalid resolution')
        if self.started_at is not None and not self.created_at<=self.started_at<self.deadline<=self.expires_at:raise ValueError('Invalid deadline')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Invalid resolution time')
        return self
class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)

def _id(value):
    try:return canonical_id(value)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_music_start_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):return Receipt.model_validate(dict(row))
def policy(session):
    item=session.execute(text('SELECT revision,mode FROM agent_music_start_policy WHERE id=1')).mappings().one_or_none()
    return dict(item) if item else {'revision':0,'mode':'review'}
def _expire(session):
    stamp=time.time()
    session.execute(text("UPDATE agent_music_start_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':stamp})
    session.execute(text("UPDATE agent_music_start_requests SET status='uncertain',resolved_at=:now WHERE status='dispatching' AND started_at<=:cutoff"),{'now':stamp,'cutoff':stamp-DISPATCH_TIMEOUT})
def context(job_id,session):
    _id(job_id)
    job=session.scalar(select(GenerationJob).where(GenerationJob.id==job_id,music_api.supported_jobs()))
    if job is None:raise HTTPException(404,'Hudební úloha nebyla nalezena.')
    seq=session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id==job_id))
    runtime=music_api.runtime_for_model(job.model)
    preference=session.get(MusicModelPreference,'main') if job.model in MODEL_IDS else None
    if job.model in MODEL_IDS and preference is None:raise HTTPException(503,'Nastavení modelu není dostupné.')
    ace_tag=sha256(str(runtime.root).encode('utf-8')).hexdigest() if job.model==acestep_worker.MODEL_ID and runtime is not None else None
    return Context(job_id=job.id,status=job.status,sequence=seq,model=job.model,preference_revision=preference.revision if preference else None,
        ace_root_tag=ace_tag,worker_mode=music_api.worker_mode(),generation_available=sys.platform.startswith('linux'),runtime_detected=runtime is not None and runtime.model_id==job.model,
        license_acknowledged=music_api.license_for_model(session,job.model))
def _check(data,session):
    current=context(data.job_id,session)
    if (current.status!='queued' or current.sequence!=data.expected_sequence or current.model!=data.model or
        current.preference_revision!=data.preference_revision or current.ace_root_tag!=data.ace_root_tag or
        current.worker_mode!='local' or not current.generation_available or not current.runtime_detected or not current.license_acknowledged):
        raise HTTPException(409,'Úloha, zdroj modelu, licence nebo pracovní proces nejsou v očekávaném stavu.')
    return current
def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(item);session.commit();return result
def submit(data,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=_row(session,data.request_id)
    if old:
        if any(old[key]!=getattr(data,key) for key in ('job_id','expected_sequence','model','preference_revision','ace_root_tag')):raise HTTPException(409,'Identifikátor patří jiné žádosti.')
        result=_view(old);session.commit();return result
    _check(data,session);setting=policy(session)
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','dispatching') THEN 1 ELSE 0 END) opened FROM agent_music_start_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['opened'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    stamp=time.time();session.execute(text('''INSERT INTO agent_music_start_requests(id,job_id,expected_sequence,model,preference_revision,ace_root_tag,policy_revision,status,created_at,expires_at)
      VALUES(:id,:job,:seq,:model,:pref,:ace,:policy,:status,:now,:expires)'''),{'id':data.request_id,'job':data.job_id,'seq':data.expected_sequence,'model':data.model,'pref':data.preference_revision,'ace':data.ace_root_tag,'policy':setting['revision'],'status':'approved' if setting['mode']=='direct' else 'pending','now':stamp,'expires':stamp+TTL})
    result=_view(_row(session,data.request_id));session.commit();return result

def _launch(receipt):
    env={key:value for key,value in os.environ.items() if not key.startswith(('NEWSRS_AGENT_','NEWSRS_MCP_'))}
    env['PYTHONPATH']=str(Path(__file__).resolve().parents[1])
    argv=[sys.executable,'-m','newsrs.music_daemon','--target-job',receipt.job_id,'--expected-sequence',str(receipt.expected_sequence),'--not-after',repr(receipt.deadline)]
    if receipt.preference_revision is not None:argv+=['--expected-preference-revision',str(receipt.preference_revision)]
    if receipt.ace_root_tag is not None:argv+=['--expected-ace-root',receipt.ace_root_tag]
    process=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True,env=env)
    try:Thread(target=process.wait,daemon=True).start()
    except RuntimeError:pass

def execute(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] in ('dispatching','launched','failed','uncertain'):
        result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='approved' or row['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost není schválena nebo se změnilo pravidlo.')
    proposal=Proposal(request_id=row['id'],job_id=row['job_id'],expected_sequence=row['expected_sequence'],model=row['model'],preference_revision=row['preference_revision'],ace_root_tag=row['ace_root_tag'])
    _check(proposal,session)
    now=time.time();deadline=min(row['expires_at'],now+CLAIM_WINDOW)
    if now>=deadline:raise HTTPException(409,'Žádost vypršela.')
    session.execute(text("UPDATE agent_music_start_requests SET status='dispatching',started_at=:now,deadline=:deadline WHERE id=:id AND status='approved'"),{'now':now,'deadline':deadline,'id':identifier})
    result=_view(_row(session,identifier));session.commit()
    try:
        _launch(result);outcome='launched'
    except OSError:outcome='failed'
    except Exception:outcome='uncertain'
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    session.execute(text("UPDATE agent_music_start_requests SET status=:status,resolved_at=:now WHERE id=:id AND status='dispatching'"),{'id':identifier,'status':outcome,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_music_start_policy LIMIT 2').fetchall();items=db.execute('SELECT * FROM agent_music_start_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(items)>MAX_REQUESTS or sum(x['status'] in ('pending','approved','dispatching') for x in items)>MAX_PENDING:raise ValueError('Too many requests')
    revision=0
    if settings:
        setting=dict(settings[0]);revision=setting['revision']
        if setting['id']!=1 or type(revision) is not int or not 1<=revision<2147483647 or setting['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    for row in items:
        result=_view(row)
        if result.policy_revision>revision:raise ValueError('Future policy')

@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def write_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_music_start_policy(id,revision,mode) VALUES(1,:revision,:mode)
          ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
        session.execute(text("UPDATE agent_music_start_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved')"),{'now':time.time()})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Receipt])
def list_requests(response:Response,status:Literal['pending','approved','dispatching','launched','failed','uncertain','expired','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    items=[_view(row) for row in session.execute(text('SELECT * FROM agent_music_start_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
    session.commit();return items
@router.get('/requests/{identifier}',response_model=Receipt)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)

@router.post('/requests/{identifier}/accept',response_model=Receipt)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved':result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or row['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
    _check(Proposal(request_id=row['id'],job_id=row['job_id'],expected_sequence=row['expected_sequence'],model=row['model'],preference_revision=row['preference_revision'],ace_root_tag=row['ace_root_tag']),session)
    session.execute(text("UPDATE agent_music_start_requests SET status='approved' WHERE id=:id"),{'id':identifier});result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Receipt)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla předána.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_music_start_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result
