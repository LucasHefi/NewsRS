"""Version-fenced, one-shot handling of interrupted VST3 publications."""
from hashlib import sha256
from datetime import datetime
import json
import os
import time
from typing import Literal

from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import vst3_api, vst3_publication as publication
from newsrs.feeds import session_for_request
from newsrs.models import GenerationJob,LyricRevision,MusicArtifact
from newsrs.music_styles import canonical_id
from newsrs.vst3_parameters import decode_parameters,encode_parameters

router=APIRouter(prefix='/api/v1/agent-vst3-recovery',tags=['agent-vst3-recovery'])
TTL=3600
TIMEOUT=1800
MAX_REQUESTS=10000
MAX_PENDING=100
Action=Literal['recover','discard']

class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    target_id:str;artifact_id:str;source_artifact_id:str
    source_title:str=Field(min_length=1,max_length=200)
    source_decision_sequence:int=Field(ge=1,le=1000000)
    source_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    snapshot_signature:str=Field(pattern=r'^[0-9a-f]{64}$')
    class_id:str=Field(pattern=r'^[0-9A-F]{32}$')
    parameters:list[vst3_api.ParameterInput]=Field(max_length=128)
    tail_seconds:int=Field(ge=0,le=10)
    clipped_samples:int=Field(ge=0,le=48000*600*2)
    latency_samples:int=Field(ge=0,le=480000)
    output_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    size_bytes:int=Field(ge=1,le=publication.MAX_BYTES)
    frames:int=Field(ge=1,le=48000*600)
    created_at:str
    file_state:Literal['missing','candidate','committed','needs_review']
    context_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    _ids=field_validator('target_id','artifact_id','source_artifact_id')(canonical_id)
    @field_validator('parameters')
    @classmethod
    def parameters_valid(cls,values):encode_parameters([x.model_dump() for x in values]);return values
    @field_validator('created_at')
    @classmethod
    def timestamp_valid(cls,value):
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:raise ValueError('Invalid timestamp')
        return value
    @model_validator(mode='after')
    def coherent(self):
        if self.artifact_id==self.source_artifact_id or self.clipped_samples>self.frames*2:raise ValueError('Invalid publication')
        return self

class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str;target_id:str;action:Action
    expected_context_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    expected_policy_revision:int=Field(ge=0,le=2147483647)
    _ids=field_validator('request_id','target_id')(canonical_id)

class Outcome(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['saved','discarded']
    artifact_id:str|None
    recovered:bool|None
    @field_validator('artifact_id')
    @classmethod
    def id_valid(cls,value):return canonical_id(value) if value is not None else None
    @model_validator(mode='after')
    def coherent(self):
        if self.state=='saved' and self.artifact_id is None:raise ValueError('Missing artifact')
        if self.state=='discarded' and (self.artifact_id is not None or self.recovered is not None):raise ValueError('Invalid discard')
        return self

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str;action:Action;target_id:str;context:Context
    context_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','approved','running','completed','uncertain','expired','rejected']
    result:Outcome|None
    created_at:float=Field(ge=0,allow_inf_nan=False);expires_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False);resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    _ids=field_validator('id','target_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if (self.target_id,self.context_sha256)!=(self.context.target_id,self.context.context_sha256):raise ValueError('Invalid context')
        if self.expires_at-self.created_at!=TTL:raise ValueError('Invalid expiry')
        if (self.started_at is not None)!=(self.status in ('running','completed','uncertain')):raise ValueError('Invalid start')
        if (self.resolved_at is not None)!=(self.status in ('completed','uncertain','expired','rejected')):raise ValueError('Invalid resolution')
        if self.started_at is not None and not self.created_at<=self.started_at<=self.expires_at:raise ValueError('Invalid start time')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Invalid resolution time')
        if (self.result is not None)!=(self.status=='completed'):raise ValueError('Invalid result')
        if self.result and self.result.state=='saved' and self.result.artifact_id!=self.context.artifact_id:raise ValueError('Wrong artifact')
        if self.result and self.result.state=='discarded' and self.action!='discard':raise ValueError('Invalid discard')
        return self

class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct'];expected_revision:int=Field(ge=0,le=2147483647)

class PendingItem(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    title:str=Field(min_length=1,max_length=200)
    file_state:Literal['busy','missing','candidate','committed','needs_review']
    _id=field_validator('request_id')(canonical_id)

class PendingPage(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    items:list[PendingItem]=Field(max_length=50)
    offset:int=Field(ge=0,le=1000000)
    next_offset:int|None=Field(ge=0,le=1000000)


def _json(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def policy(action,session):
    row=session.execute(text('SELECT revision,mode FROM agent_vst3_recovery_policy WHERE action=:action'),{'action':action}).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def _row(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID žádosti.') from None
    return session.execute(text('SELECT * FROM agent_vst3_recovery_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    data=dict(row);data['context']=json.loads(data.pop('context_json'));raw=data.pop('result_json');data['result']=json.loads(raw) if raw is not None else None
    return Receipt.model_validate(data)
def _expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_vst3_recovery_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':now})
    session.execute(text("UPDATE agent_vst3_recovery_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':now,'cutoff':now-TIMEOUT})

def _file_signature(info):
    if info is None:return None
    return [info.st_dev,info.st_ino,info.st_mode,info.st_uid,info.st_nlink,info.st_size,info.st_mtime_ns,info.st_ctime_ns]

def _capture(identifier,session):
    """Caller holds publication_lock and a SQLite transaction."""
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID zpracování.') from None
    row=publication.pending_row(session,identifier)
    if row is None:raise HTTPException(404,'Přerušené uložení nebylo nalezeno.')
    if not publication.valid_row(row):raise HTTPException(409,'Záznam vyžaduje ruční kontrolu.')
    source=session.get(MusicArtifact,row.source_artifact_id);job=session.get(GenerationJob,source.job_id) if source else None
    lyric=session.get(LyricRevision,job.lyric_revision_id) if job else None
    if lyric is None:raise HTTPException(409,'Zdroj nelze ověřit.')
    folder=publication.folder_fd()
    try:
        stage_name,final_name=publication._names(row)
        stage=publication._info(folder,stage_name);final=publication._info(folder,final_name)
        state=publication.candidate_state(session,row,busy=False)
        value={'target_id':row.request_id,'artifact_id':row.artifact_id,'source_artifact_id':row.source_artifact_id,
            'source_title':lyric.title,'source_decision_sequence':row.source_decision_sequence,'source_sha256':row.source_sha256,
            'snapshot_signature':row.snapshot_signature,'class_id':row.class_id,'parameters':decode_parameters(row.parameters_json),
            'tail_seconds':row.tail_seconds,'clipped_samples':row.clipped_samples,'latency_samples':row.latency_samples,
            'output_sha256':row.output_sha256,'size_bytes':row.size_bytes,'frames':row.frames,
            'created_at':row.created_at.isoformat(),'file_state':state}
        bound={'context':value,'stage':_file_signature(stage),'final':_file_signature(final)}
        digest=sha256(_json(bound).encode('utf-8')).hexdigest()
        return Context(**value,context_sha256=digest)
    finally:os.close(folder)

def context(identifier,session):
    with publication.publication_lock():
        session.execute(text('BEGIN'));result=_capture(identifier,session);session.commit();return result


def _saved_matches(session,ctx):
    saved=vst3_api._saved_derivation(session,ctx.target_id)
    if saved is None:return False
    artifact=session.get(MusicArtifact,saved.artifact_id)
    return bool(artifact and (saved.artifact_id,saved.source_artifact_id,saved.source_decision_sequence,saved.source_sha256,
        saved.snapshot_signature,saved.class_id,saved.parameters_json,saved.tail_seconds,saved.clipped_samples,saved.latency_samples,
        artifact.sha256,artifact.size_bytes,artifact.frames)==(ctx.artifact_id,ctx.source_artifact_id,ctx.source_decision_sequence,ctx.source_sha256,
        ctx.snapshot_signature,ctx.class_id,encode_parameters([x.model_dump() for x in ctx.parameters]),ctx.tail_seconds,ctx.clipped_samples,
        ctx.latency_samples,ctx.output_sha256,ctx.size_bytes,ctx.frames))

def _reconcile(session,row):
    if row['status'] not in ('running','uncertain'):return row
    receipt=_view(row)
    if not _saved_matches(session,receipt.context):return row
    result=Outcome(state='saved',artifact_id=receipt.context.artifact_id,recovered=None)
    session.execute(text("UPDATE agent_vst3_recovery_requests SET status='completed',result_json=:result,resolved_at=:now WHERE id=:id AND status IN ('running','uncertain')"),
                    {'id':receipt.id,'result':_json(result.model_dump()),'now':max(time.time(),receipt.started_at)})
    return _row(session,receipt.id)

def lookup(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    row=_reconcile(session,row);result=_view(row);session.commit();return result

def submit(data,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=_row(session,data.request_id)
    if old:
        value=_view(old)
        if (value.target_id,value.action,value.context_sha256,value.policy_revision)!=(data.target_id,data.action,data.expected_context_sha256,data.expected_policy_revision):raise HTTPException(409,'UUID patří jiné žádosti.')
        old=_reconcile(session,old);result=_view(old);session.commit();return result
    session.commit()
    with publication.publication_lock():
        session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=_row(session,data.request_id)
        if old:
            value=_view(old)
            if (value.target_id,value.action,value.context_sha256,value.policy_revision)!=(data.target_id,data.action,data.expected_context_sha256,data.expected_policy_revision):raise HTTPException(409,'UUID patří jiné žádosti.')
            old=_reconcile(session,old);result=_view(old);session.commit();return result
        setting=policy(data.action,session)
        if setting['revision']!=data.expected_policy_revision:raise HTTPException(409,'Pravidlo se změnilo.')
        ctx=_capture(data.target_id,session)
        if ctx.context_sha256!=data.expected_context_sha256:raise HTTPException(409,'Přerušené uložení se změnilo.')
        if data.action=='recover' and ctx.file_state not in ('candidate','committed'):raise HTTPException(409,'Tento stav nelze bezpečně obnovit.')
        counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status IN ('pending','approved') THEN 1 ELSE 0 END) AS pending FROM agent_vst3_recovery_requests")).mappings().one()
        if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
        now=time.time();status='pending' if setting['mode']=='review' else 'approved'
        session.execute(text('''INSERT INTO agent_vst3_recovery_requests(id,action,target_id,context_json,context_sha256,policy_revision,status,created_at,expires_at)
          VALUES(:id,:action,:target,:context,:sha,:revision,:status,:now,:expires)'''),{'id':data.request_id,'action':data.action,'target':data.target_id,'context':_json(ctx.model_dump()),'sha':ctx.context_sha256,'revision':setting['revision'],'status':status,'now':now,'expires':now+TTL})
        result=_view(_row(session,data.request_id));session.commit();return result

def execute(identifier,session,action):
    # Lock ordering is shared with ordinary recovery: publication first, then DB.
    with publication.publication_lock():
        session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
        if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
        if row['action']!=action:raise HTTPException(403,'Žádost vyžaduje jiné oprávnění.')
        row=_reconcile(session,row)
        if row['status'] in ('running','completed','uncertain'):
            result=_view(row);session.commit();return result
        setting=policy(row['action'],session)
        if row['status']!='approved' or row['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost nebyla schválena nebo se změnilo pravidlo.')
        if session.execute(text("SELECT 1 FROM agent_vst3_recovery_requests WHERE status='running' LIMIT 1")).first():raise HTTPException(409,'Jiné agentní obnovení právě probíhá.')
        ctx=_capture(row['target_id'],session)
        if ctx.context_sha256!=row['context_sha256']:raise HTTPException(409,'Přerušené uložení se změnilo.')
        now=time.time()
        if now<row['created_at'] or now>=row['expires_at']:raise HTTPException(409,'Čas žádosti nelze ověřit nebo žádost vypršela.')
        session.execute(text("UPDATE agent_vst3_recovery_requests SET status='running',started_at=:now WHERE id=:id AND status='approved'"),{'id':identifier,'now':now})
        session.commit();outcome=None
        try:
            value=publication.publish(session,row['target_id'],recovered=True) if row['action']=='recover' else publication.discard(session,row['target_id'])
            if value['state']=='saved':outcome=Outcome(state='saved',artifact_id=value['artifact_id'],recovered=value.get('recovered'))
            elif value['state']=='discarded':outcome=Outcome(state='discarded',artifact_id=None,recovered=None)
        except Exception:
            session.rollback()
        session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
        if outcome is not None:
            session.execute(text("UPDATE agent_vst3_recovery_requests SET status='completed',result_json=:result,resolved_at=:now WHERE id=:id AND status IN ('running','uncertain')"),{'id':identifier,'result':_json(outcome.model_dump()),'now':max(time.time(),now)})
        else:
            row=_reconcile(session,row)
            if row['status']=='running':
                session.execute(text("UPDATE agent_vst3_recovery_requests SET status='uncertain',resolved_at=:now WHERE id=:id AND status='running'"),{'id':identifier,'now':max(time.time(),now)})
        result=_view(_row(session,identifier));session.commit();return result

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_vst3_recovery_policy LIMIT 3').fetchall()
    rows=db.execute('SELECT * FROM agent_vst3_recovery_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>2 or len(rows)>MAX_REQUESTS:raise ValueError('Too many recovery requests')
    revisions={action:0 for action in ('recover','discard')}
    for setting in settings:
        data=dict(setting);action=data['action'];revision=data['revision']
        if action not in revisions or type(revision) is not int or not 1<=revision<=2147483647 or data['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
        revisions[action]=revision
    pending=running=0
    for row in rows:
        result=_view(row)
        if result.policy_revision>revisions[result.action] or _json(result.context.model_dump())!=row['context_json']:raise ValueError('Invalid context')
        pending+=int(result.status in ('pending','approved'));running+=int(result.status=='running')
        if result.result is not None:
            if _json(result.result.model_dump())!=row['result_json']:raise ValueError('Invalid result')
            if result.result.state=='saved':
                saved=db.execute('''SELECT d.artifact_id,d.source_artifact_id,d.source_decision_sequence,d.source_sha256,d.snapshot_signature,d.class_id,d.parameters_json,d.tail_seconds,d.clipped_samples,d.latency_samples,a.sha256,a.size_bytes,a.frames
                    FROM vst3_derivations d JOIN music_artifacts a ON a.id=d.artifact_id WHERE d.request_id=?''',(result.target_id,)).fetchone()
                c=result.context;expected=(c.artifact_id,c.source_artifact_id,c.source_decision_sequence,c.source_sha256,c.snapshot_signature,c.class_id,encode_parameters([x.model_dump() for x in c.parameters]),c.tail_seconds,c.clipped_samples,c.latency_samples,c.output_sha256,c.size_bytes,c.frames)
                if saved is None or tuple(saved)!=expected:raise ValueError('Invalid saved provenance')
    if pending>MAX_PENDING or running>1:raise ValueError('Too many open requests')

@router.get('/settings/{action}')
def read_settings(action:Action,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(action,session)
@router.put('/settings/{action}')
def write_settings(action:Action,data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(action,session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:
        if old['revision']>=2147483647:raise HTTPException(409,'Byl dosažen limit verzí pravidla.')
        session.execute(text('''INSERT INTO agent_vst3_recovery_policy(action,revision,mode) VALUES(:action,:revision,:mode)
          ON CONFLICT(action) DO UPDATE SET revision=:revision,mode=:mode'''),{'action':action,'revision':old['revision']+1,'mode':data.mode})
        session.execute(text("UPDATE agent_vst3_recovery_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE action=:action AND status IN ('pending','approved')"),{'action':action,'now':time.time()})
    result=policy(action,session);session.commit();return result
@router.get('/requests',response_model=list[Receipt])
def list_requests(response:Response,status:Literal['pending','approved','running','completed','uncertain','expired','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    rows=session.execute(text('SELECT * FROM agent_vst3_recovery_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings().all()
    result=[_view(_reconcile(session,row)) for row in rows];session.commit();return result
@router.get('/requests/{identifier}',response_model=Receipt)
def request_detail(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Receipt)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    with publication.publication_lock():
        session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
        if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
        if row['status']=='approved':result=_view(row);session.commit();return result
        setting=policy(row['action'],session)
        if row['status']!='pending' or setting['mode']!='review' or setting['revision']!=row['policy_revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
        if _capture(row['target_id'],session).context_sha256!=row['context_sha256']:raise HTTPException(409,'Přerušené uložení se změnilo.')
        session.execute(text("UPDATE agent_vst3_recovery_requests SET status='approved' WHERE id=:id"),{'id':identifier})
        result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Receipt)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla předána.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_vst3_recovery_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result
