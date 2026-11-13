"""Reviewed, one-shot offline VST3 render of an approved source track."""
import json
import time
from typing import Literal

from fastapi import APIRouter,Depends,HTTPException,Query,Request,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import vst3_api
from newsrs.agent_vst3_scan import Paths
from newsrs.feeds import session_for_request
from newsrs.models import GenerationJob, LyricRevision
from newsrs.music_styles import canonical_id
from newsrs.tracks import _artifact_present, _latest_decision
from newsrs.vst3_chain import MAX_EFFECTS, approved_depth
from newsrs.vst3_parameters import encode_parameters, decode_parameters
from newsrs.vst3_publication import approved_source, pending_row, candidate_state, lock_is_busy

router=APIRouter(prefix='/api/v1/agent-vst3-render',tags=['agent-vst3-render'])
TTL=3600
TIMEOUT=1800
MAX_REQUESTS=10000
MAX_PENDING=100

class Proposal(Paths):
    request_id:str
    artifact_id:str
    expected_decision_sequence:int=Field(ge=1,le=1000000)
    expected_source_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    snapshot_signature:str=Field(pattern=r'^[0-9a-f]{64}$')
    class_id:str=Field(pattern=r'^[0-9A-F]{32}$')
    parameters:list[vst3_api.ParameterInput]=Field(max_length=128)
    tail_seconds:int=Field(ge=0,le=10)
    expected_policy_revision:int=Field(ge=0,le=2147483647)
    _ids=field_validator('request_id','artifact_id')(canonical_id)
    @field_validator('parameters')
    @classmethod
    def parameters_valid(cls,values):
        encode_parameters([x.model_dump() for x in values]);return values

class Source(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    artifact_id:str
    title:str=Field(min_length=1,max_length=200)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    size_bytes:int=Field(ge=1,le=48000*600*4+1024*1024)
    frames:int=Field(ge=1,le=48000*600)
    depth:int=Field(ge=0,lt=MAX_EFFECTS)
    decision_sequence:int=Field(ge=1,le=1000000)
    _id=field_validator('artifact_id')(canonical_id)

class Saved(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    artifact_id:str;request_id:str;source_artifact_id:str
    source_decision_sequence:int=Field(ge=1,le=1000000)
    class_id:str=Field(pattern=r'^[0-9A-F]{32}$')
    snapshot_signature:str=Field(pattern=r'^[0-9a-f]{64}$')
    parameters:list[vst3_api.ParameterInput]=Field(max_length=128)
    latency_samples:int=Field(ge=0,le=480000)
    clipped_samples:int=Field(ge=0,le=48000*600*2)
    tail_seconds:int=Field(ge=0,le=10)
    status:Literal['draft','approved','rejected']
    _ids=field_validator('artifact_id','request_id','source_artifact_id')(canonical_id)
    @field_validator('parameters')
    @classmethod
    def parameters_valid(cls,values):encode_parameters([x.model_dump() for x in values]);return values

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str;proposal:Proposal;source:Source
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','approved','running','completed','failed','uncertain','expired','rejected']
    result:Saved|None
    error_code:Literal['render_rejected']|None
    recovery_state:Literal['busy','missing','candidate','committed','needs_review']|None
    created_at:float=Field(ge=0,allow_inf_nan=False);expires_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False);resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        p=self.proposal;s=self.source
        if (p.request_id,p.artifact_id,p.expected_source_sha256,p.expected_decision_sequence,p.expected_policy_revision)!=(self.id,s.artifact_id,s.sha256,s.decision_sequence,self.policy_revision):raise ValueError('Žádost neodpovídá zdroji.')
        if self.expires_at-self.created_at!=TTL:raise ValueError('Neplatná doba žádosti.')
        if (self.started_at is not None)!=(self.status in ('running','completed','failed','uncertain')):raise ValueError('Neplatné zahájení.')
        if (self.resolved_at is not None)!=(self.status in ('completed','failed','uncertain','expired','rejected')):raise ValueError('Neplatné dokončení.')
        if self.started_at is not None and not self.created_at<=self.started_at<=self.expires_at:raise ValueError('Neplatný čas zahájení.')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Neplatný čas dokončení.')
        if (self.result is not None)!=(self.status=='completed') or (self.error_code is not None)!=(self.status=='failed'):raise ValueError('Neplatný výsledek.')
        if self.result:
            r=self.result
            if (r.request_id,r.source_artifact_id,r.source_decision_sequence,r.class_id,r.snapshot_signature,r.tail_seconds)!=(self.id,p.artifact_id,p.expected_decision_sequence,p.class_id,p.snapshot_signature,p.tail_seconds):raise ValueError('Výsledek neodpovídá žádosti.')
            if encode_parameters([x.model_dump() for x in r.parameters])!=encode_parameters([x.model_dump() for x in p.parameters]):raise ValueError('Parametry neodpovídají žádosti.')
        return self

class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct'];expected_revision:int=Field(ge=0,le=2147483647)


def _json(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def _input(proposal):
    value=proposal.model_dump();value['parameters']=decode_parameters(encode_parameters(value['parameters']));return _json(value)
def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_vst3_render_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def _row(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID žádosti.') from None
    return session.execute(text('SELECT * FROM agent_vst3_render_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row,recovery_state=None):
    data=dict(row);data['proposal']=json.loads(data.pop('request_json'));data['source']=json.loads(data.pop('source_json'));raw=data.pop('result_json');data['result']=json.loads(raw) if raw is not None else None;data['recovery_state']=recovery_state
    return Receipt.model_validate(data)
def _expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_vst3_render_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':now})
    session.execute(text("UPDATE agent_vst3_render_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':now,'cutoff':now-TIMEOUT})

def _source(proposal,session):
    artifact,_=approved_source(session,proposal.artifact_id,proposal.expected_decision_sequence)
    if artifact.sha256!=proposal.expected_source_sha256:raise HTTPException(409,'Otisk zdrojové skladby se změnil.')
    job=session.get(GenerationJob,artifact.job_id);lyric=session.get(LyricRevision,job.lyric_revision_id) if job else None
    depth=approved_depth(session,job,_latest_decision) if job else None
    if lyric is None or depth is None or depth>=MAX_EFFECTS or not _artifact_present(artifact):raise HTTPException(409,'Zdrojovou skladbu nebo její původ nelze ověřit.')
    if artifact.frames+proposal.tail_seconds*48000>48000*600:raise HTTPException(409,'Skladba je pro zpracování příliš dlouhá.')
    return Source(artifact_id=artifact.id,title=lyric.title,sha256=artifact.sha256,size_bytes=artifact.size_bytes,frames=artifact.frames,depth=depth,decision_sequence=proposal.expected_decision_sequence)

def _recovery(session,row):
    publication=pending_row(session,row['id'])
    if publication is None:return None
    p=_view(row).proposal
    if (publication.source_artifact_id,publication.source_decision_sequence,publication.source_sha256,publication.snapshot_signature,publication.class_id,publication.tail_seconds)!=(p.artifact_id,p.expected_decision_sequence,p.expected_source_sha256,p.snapshot_signature,p.class_id,p.tail_seconds):return 'needs_review'
    if publication.parameters_json!=encode_parameters([x.model_dump() for x in p.parameters]):return 'needs_review'
    try:return candidate_state(session,publication,busy=lock_is_busy())
    except HTTPException:return 'needs_review'

def _reconcile(session,row):
    if row['status'] not in ('running','uncertain','failed'):return row
    saved=vst3_api._saved_derivation(session,row['id'])
    if saved is None:return row
    current=_view(row);p=current.proposal
    if saved.source_sha256!=p.expected_source_sha256:return row
    try:
        data=vst3_api.SaveInput(**p.model_dump(exclude={'expected_source_sha256','expected_policy_revision'}),confirmed=True)
        result=Saved.model_validate(vst3_api._match_saved(session,saved,data))
        Receipt(**(current.model_dump()|{'status':'completed','result':result,'error_code':None,'recovery_state':None,'resolved_at':max(time.time(),current.started_at)}))
    except (HTTPException,ValueError,TypeError):return row
    session.execute(text("UPDATE agent_vst3_render_requests SET status='completed',result_json=:result,resolved_at=:now,error_code=NULL WHERE id=:id AND status IN ('running','uncertain','failed')"),{'id':row['id'],'result':_json(result.model_dump()),'now':max(time.time(),current.started_at)})
    return _row(session,row['id'])

def lookup(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    row=_reconcile(session,row);result=_view(row,_recovery(session,row));session.commit();return result

def submit(data,session):
    encoded=_input(data);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,data.request_id)
    if row:
        if row['request_json']!=encoded:raise HTTPException(409,'UUID patří jiné žádosti.')
        row=_reconcile(session,row);result=_view(row,_recovery(session,row));session.commit();return result
    setting=policy(session)
    if setting['revision']!=data.expected_policy_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    source=_source(data,session)
    if vst3_api._saved_derivation(session,data.request_id) or pending_row(session,data.request_id):raise HTTPException(409,'UUID patří jinému zpracování.')
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status IN ('pending','approved') THEN 1 ELSE 0 END) AS pending FROM agent_vst3_render_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    now=time.time();status='pending' if setting['mode']=='review' else 'approved'
    session.execute(text('''INSERT INTO agent_vst3_render_requests(id,request_json,source_json,policy_revision,status,created_at,expires_at)
      VALUES(:id,:request,:source,:revision,:status,:now,:expires)'''),{'id':data.request_id,'request':encoded,'source':_json(source.model_dump()),'revision':setting['revision'],'status':status,'now':now,'expires':now+TTL})
    result=_view(_row(session,data.request_id));session.commit();return result


def execute(identifier,request,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    row=_reconcile(session,row)
    if row['status'] in ('running','completed','failed','uncertain'):
        result=_view(row,_recovery(session,row));session.commit();return result
    setting=policy(session)
    if row['status']!='approved' or row['policy_revision']!=setting['revision']:
        raise HTTPException(409,'Žádost nebyla schválena nebo se změnilo pravidlo.')
    if session.execute(text("SELECT 1 FROM agent_vst3_render_requests WHERE status='running' LIMIT 1")).first():
        raise HTTPException(409,'Jiné agentní VST3 zpracování právě probíhá.')
    receipt=_view(row);proposal=receipt.proposal
    if _source(proposal,session)!=receipt.source:raise HTTPException(409,'Zdrojová skladba se změnila.')
    now=time.time()
    if now<row['created_at'] or now>=row['expires_at']:raise HTTPException(409,'Čas žádosti nelze ověřit nebo žádost vypršela.')
    session.execute(text("UPDATE agent_vst3_render_requests SET status='running',started_at=:now WHERE id=:id AND status='approved'"),{'id':identifier,'now':now})
    session.commit()
    outcome='uncertain';error=None
    try:
        data=vst3_api.SaveInput(**proposal.model_dump(exclude={'expected_source_sha256','expected_policy_revision'}),confirmed=True)
        vst3_api._render_to_library(data,request,Response(),session,expected_source_sha256=proposal.expected_source_sha256)
    except HTTPException:
        session.rollback()
        try:
            if vst3_api._saved_derivation(session,identifier) is None and pending_row(session,identifier) is None:
                outcome='failed';error='render_rejected'
        except Exception:outcome='uncertain';error=None
        session.rollback()
    except Exception:
        session.rollback()
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier);row=_reconcile(session,row)
    if row['status']=='running':
        session.execute(text("UPDATE agent_vst3_render_requests SET status=:status,error_code=:error,resolved_at=:now WHERE id=:id AND status='running'"),{'id':identifier,'status':outcome,'error':error,'now':max(time.time(),now)})
    row=_row(session,identifier);result=_view(row,_recovery(session,row));session.commit();return result


def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_vst3_render_policy LIMIT 2').fetchall()
    requests=db.execute('SELECT * FROM agent_vst3_render_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS:raise ValueError('Too many render requests')
    revision=0
    if settings:
        setting=dict(settings[0]);revision=setting['revision']
        if setting['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or setting['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    pending=0;running=0
    for row in requests:
        result=_view(row)
        if result.policy_revision>revision or _input(result.proposal)!=row['request_json'] or _json(result.source.model_dump())!=row['source_json']:raise ValueError('Invalid request')
        pending+=int(result.status in ('pending','approved'));running+=int(result.status=='running')
        if result.result is not None:
            if _json(result.result.model_dump())!=row['result_json']:raise ValueError('Invalid result')
            saved=db.execute('''SELECT artifact_id,source_artifact_id,source_decision_sequence,source_sha256,
                snapshot_signature,class_id,parameters_json,tail_seconds,latency_samples,clipped_samples
                FROM vst3_derivations WHERE request_id=?''',(result.id,)).fetchone()
            r=result.result;p=result.proposal
            expected=(r.artifact_id,p.artifact_id,p.expected_decision_sequence,p.expected_source_sha256,p.snapshot_signature,p.class_id,
                encode_parameters([x.model_dump() for x in p.parameters]),p.tail_seconds,r.latency_samples,r.clipped_samples)
            if saved is None or tuple(saved)!=expected:raise ValueError('Render result does not match provenance')
    if pending>MAX_PENDING or running>1:raise ValueError('Too many open renders')

@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def write_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:
        if old['revision']>=2147483647:raise HTTPException(409,'Byl dosažen limit verzí pravidla.')
        session.execute(text('''INSERT INTO agent_vst3_render_policy(id,revision,mode) VALUES(1,:revision,:mode)
          ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
        session.execute(text("UPDATE agent_vst3_render_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved')"),{'now':time.time()})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Receipt])
def list_requests(response:Response,status:Literal['pending','approved','running','completed','failed','uncertain','expired','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    rows=session.execute(text('SELECT * FROM agent_vst3_render_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings().all()
    result=[]
    for row in rows:
        row=_reconcile(session,row)
        result.append(_view(row,_recovery(session,row)))
    session.commit();return result
@router.get('/requests/{identifier}',response_model=Receipt)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return lookup(identifier,session)

@router.post('/requests/{identifier}/accept',response_model=Receipt)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved':result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or setting['revision']!=row['policy_revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
    receipt=_view(row)
    if _source(receipt.proposal,session)!=receipt.source:raise HTTPException(409,'Zdrojová skladba se změnila.')
    session.execute(text("UPDATE agent_vst3_render_requests SET status='approved' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Receipt)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla předána.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_vst3_render_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result
