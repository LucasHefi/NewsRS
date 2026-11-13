"""journal for reviewed, one-shot live VST3 compatibility checks."""
import hmac
import json
import re
import time
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from newsrs import vst3_api
from newsrs.agent_hls_status import _dataset_tag
from newsrs.live_vst3_config import LiveVst3Config
from newsrs.music_styles import canonical_id
from newsrs.vst3_process import Vst3Error

TTL=300
TIMEOUT=300
MAX_REQUESTS=10000
MAX_OPEN=100

class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    config:LiveVst3Config
    expected_policy_revision:int=Field(ge=0,lt=2147483647)
    _id=field_validator('request_id')(canonical_id)
    @model_validator(mode='after')
    def confirmed(self):
        if not self.config.confirmed:raise ValueError('Zkoušku je nutné výslovně navrhnout.')
        return self

class Result(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    checked:Literal[True]
    frames:Literal[512]
    sample_rate:Literal[48000]
    latency_frames:int=Field(ge=0,le=2147483647)

class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    proposal:Proposal
    status:Literal['pending','approved','running','completed','uncertain','expired','rejected']
    result:Result|None
    created_at:float=Field(ge=0,allow_inf_nan=False)
    expires_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False)
    resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    @model_validator(mode='after')
    def coherent(self):
        if self.expires_at-self.created_at!=TTL:raise ValueError('Neplatná platnost.')
        if (self.started_at is not None)!=(self.status in ('running','completed','uncertain')):raise ValueError('Neplatný začátek.')
        if (self.resolved_at is not None)!=(self.status in ('completed','uncertain','expired','rejected')):raise ValueError('Neplatné ukončení.')
        if (self.result is not None)!=(self.status=='completed'):raise ValueError('Neplatný výsledek.')
        if self.started_at is not None and not self.created_at<=self.started_at<self.expires_at:raise ValueError('Neplatný čas začátku.')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Neplatný čas ukončení.')
        return self

def _canonical(data):return json.dumps(data.model_dump(mode='json'),sort_keys=True,separators=(',',':'),ensure_ascii=True)
def _row(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    return session.execute(text('SELECT * FROM agent_vst3_live_check_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    return Review(proposal=Proposal.model_validate_json(row['input_json']),status=row['status'],result=json.loads(row['result_json']) if row['result_json'] is not None else None,created_at=row['created_at'],expires_at=row['expires_at'],started_at=row['started_at'],resolved_at=row['resolved_at'])
def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_vst3_live_check_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_vst3_live_check_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':now})
    session.execute(text("UPDATE agent_vst3_live_check_requests SET status='uncertain',resolved_at=MAX(:now,started_at) WHERE status='running' AND started_at<=:cutoff"),{'now':now,'cutoff':now-TIMEOUT})
def lookup(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result

def submit(data,session):
    encoded=_canonical(data);session.execute(text('BEGIN IMMEDIATE'));expire(session);old=_row(session,data.request_id)
    if old:
        if old['input_json']!=encoded:raise HTTPException(409,'Identifikátor patří jiné žádosti.')
        result=_view(old);session.commit();return result
    setting=policy(session)
    if setting['revision']!=data.expected_policy_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','running') THEN 1 ELSE 0 END) opened FROM agent_vst3_live_check_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['opened'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    now=time.time();session.execute(text('''INSERT INTO agent_vst3_live_check_requests(id,input_json,dataset_tag,policy_revision,status,created_at,expires_at)
        VALUES(:id,:input,:dataset,:revision,:status,:now,:expires)'''),{'id':data.request_id,'input':encoded,'dataset':_dataset_tag(),'revision':setting['revision'],'status':'approved' if setting['mode']=='direct' else 'pending','now':now,'expires':now+TTL})
    result=_view(_row(session,data.request_id));session.commit();return result

def set_policy(mode,expected_revision,session):
    if mode not in ('review','direct') or type(expected_revision) is not int or not 0<=expected_revision<2147483647:raise HTTPException(422,'Neplatné pravidlo.')
    session.execute(text('BEGIN IMMEDIATE'));expire(session);old=policy(session)
    if old['revision']!=expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=mode:
        if session.execute(text("SELECT 1 FROM agent_vst3_live_check_requests WHERE status='running' LIMIT 1")).first():raise HTTPException(409,'Zkouška právě probíhá.')
        session.execute(text('''INSERT INTO agent_vst3_live_check_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':mode})
        session.execute(text("UPDATE agent_vst3_live_check_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved')"),{'now':time.time()})
    result=policy(session);session.commit();return result

def decide(identifier,accept,session):
    session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or row['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnilo.')
    if accept:session.execute(text("UPDATE agent_vst3_live_check_requests SET status='approved' WHERE id=:id"),{'id':identifier})
    else:session.execute(text("UPDATE agent_vst3_live_check_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result

def execute(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] in ('running','completed','uncertain'):
        result=_view(row);session.commit();return result
    setting=policy(session);now=time.time()
    if row['status']!='approved' or row['policy_revision']!=setting['revision'] or row['dataset_tag']!=_dataset_tag() or not row['created_at']<=now<row['expires_at']:
        raise HTTPException(409,'Žádost, pravidlo nebo datová sada se změnily.')
    if session.execute(text("SELECT 1 FROM agent_vst3_live_check_requests WHERE status='running' LIMIT 1")).first():raise HTTPException(409,'Jiná zkouška právě probíhá.')
    if not vst3_api._available() or not vst3_api._scan_lock.acquire(blocking=False):raise HTTPException(409,'Zkouška není dostupná nebo jiný efekt běží.')
    try:
        session.execute(text("UPDATE agent_vst3_live_check_requests SET status='running',started_at=:now WHERE id=:id"),{'now':now,'id':identifier});session.commit()
        value=None;config=_view(row).proposal.config
        try:
            with vst3_api.stage_vst3(config.host_path,config.plugin_path) as snap:
                if not hmac.compare_digest(snap['signature'],config.snapshot_signature):raise Vst3Error('Snapshot changed')
                with vst3_api.Vst3LivePCM(snap['host'],snap['plugin'],config.class_id,parameters=[item.model_dump() for item in config.parameters]) as effect:
                    output=effect.process(bytes(512*4))
                    if len(output)!=512*4:raise Vst3Error('Incomplete block')
                    value=Result(checked=True,frames=512,sample_rate=48000,latency_frames=effect.latency_frames)
        except Exception:value=None
        session.execute(text('BEGIN IMMEDIATE'));expire(session)
        session.execute(text("UPDATE agent_vst3_live_check_requests SET status=:status,result_json=:result,resolved_at=MAX(:now,started_at) WHERE id=:id AND status='running'"),{'id':identifier,'status':'completed' if value else 'uncertain','result':_canonical(value) if value else None,'now':time.time()})
        result=_view(_row(session,identifier));session.commit();return result
    finally:vst3_api._scan_lock.release()

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_vst3_live_check_policy LIMIT 2').fetchall();rows=db.execute('SELECT * FROM agent_vst3_live_check_requests LIMIT ?',(MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(rows)>MAX_REQUESTS:raise ValueError('Příliš mnoho žádostí.')
    revision=0
    for row in settings:
        if row['id']!=1 or type(row['revision']) is not int or not 1<=row['revision']<=2147483647 or row['mode'] not in ('review','direct'):raise ValueError('Neplatné pravidlo.')
        revision=row['revision']
    if sum(row['status'] in ('pending','approved','running') for row in rows)>MAX_OPEN or sum(row['status']=='running' for row in rows)>1:raise ValueError('Příliš mnoho otevřených žádostí.')
    for row in rows:
        view=_view(row)
        if (view.proposal.request_id!=row['id'] or _canonical(view.proposal)!=row['input_json'] or view.proposal.expected_policy_revision!=row['policy_revision'] or row['policy_revision']>revision or not re.fullmatch(r'[0-9a-f]{64}',row['dataset_tag']) or (view.result is not None and _canonical(view.result)!=row['result_json'])):raise ValueError('Neplatná žádost.')
