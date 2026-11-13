"""Reviewed one-shot discovery in an immutable, pinned VST3 snapshot."""
import hmac
import json
from pathlib import Path
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import vst3_api
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id
from newsrs.vst3_process import Vst3Error

router=APIRouter(prefix='/api/v1/agent-vst3-scan',tags=['agent-vst3-scan'])
TTL=3600
TIMEOUT=1800
MAX_REQUESTS=10000
MAX_PENDING=100
MAX_RESULT=4*1024*1024-65536
MAX_STORED=256*1024*1024

class Paths(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    host_path:str=Field(min_length=1,max_length=4096)
    plugin_path:str=Field(min_length=1,max_length=4096)
    @field_validator('host_path','plugin_path')
    @classmethod
    def path(cls,value):
        if not Path(value).is_absolute() or any(ord(ch)<32 or ord(ch)==127 or 0xD800<=ord(ch)<=0xDFFF for ch in value):raise ValueError('Je nutné zadat platnou úplnou cestu.')
        return value

class Inspection(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    snapshot_signature:str=Field(pattern=r'^[0-9a-f]{64}$')
    files:int=Field(ge=1,le=4096)
    entries:int=Field(ge=2,le=4096)
    bytes:int=Field(ge=0,le=512*1024*1024)

class Proposal(Paths):
    request_id:str
    action:Literal['classes','parameters']
    class_id:str|None=Field(pattern=r'^[0-9A-F]{32}$')
    snapshot_signature:str=Field(pattern=r'^[0-9a-f]{64}$')
    expected_policy_revision:int=Field(ge=0,le=2147483647)
    _id=field_validator('request_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if (self.class_id is None)!=(self.action=='classes'):raise ValueError('Neplatná třída efektu.')
        return self

class ClassInfo(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    class_id:str=Field(pattern=r'^[0-9A-F]{32}$')
    name:str=Field(min_length=1,max_length=1024)
    vendor:str=Field(max_length=1024)
    version:str=Field(max_length=1024)
    @field_validator('name','vendor','version')
    @classmethod
    def printable(cls,value):
        if any(ord(ch)<32 or ord(ch)==127 or 0xD800<=ord(ch)<=0xDFFF for ch in value):raise ValueError('Neplatný údaj efektu.')
        return value

class ParameterInfo(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
    id:int=Field(ge=0,le=0xffffffff)
    title:str=Field(min_length=1,max_length=1024)
    unit:str=Field(max_length=1024)
    steps:int=Field(ge=0,le=1000000)
    flags:int=Field(ge=0,le=2147483647)
    default:float=Field(ge=0,le=1)
    current:float=Field(ge=0,le=1)
    editable:bool
    @field_validator('title','unit')
    @classmethod
    def printable(cls,value):return ClassInfo.printable(value)
    @model_validator(mode='after')
    def flags_match(self):
        if self.editable!=(bool(self.flags&1) and not bool(self.flags&(2|16|32768))):raise ValueError('Neplatný příznak parametru.')
        return self

class ScanResult(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    snapshot_signature:str=Field(pattern=r'^[0-9a-f]{64}$')
    action:Literal['classes','parameters']
    class_id:str|None=Field(pattern=r'^[0-9A-F]{32}$')
    classes:list[ClassInfo]|None=Field(max_length=512)
    parameters:list[ParameterInfo]|None=Field(max_length=1024)
    compatibility_verified:Literal[False]=False
    @model_validator(mode='after')
    def coherent(self):
        if self.action=='classes':
            if self.classes is None or self.class_id is not None or self.parameters is not None:raise ValueError('Neplatný seznam tříd.')
            if len({x.class_id for x in self.classes})!=len(self.classes):raise ValueError('Duplicitní třída.')
        else:
            if self.parameters is None or self.class_id is None or self.classes is not None:raise ValueError('Neplatný seznam parametrů.')
            if len({x.id for x in self.parameters})!=len(self.parameters):raise ValueError('Duplicitní parametr.')
        return self

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str;host_path:str;plugin_path:str
    action:Literal['classes','parameters'];class_id:str|None
    snapshot_signature:str;policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','approved','running','completed','failed','uncertain','expired','rejected']
    result:ScanResult|None
    error_code:Literal['unavailable','changed','scan_failed','storage_limit']|None
    created_at:float=Field(ge=0,allow_inf_nan=False);expires_at:float=Field(ge=0,allow_inf_nan=False)
    started_at:float|None=Field(ge=0,allow_inf_nan=False);resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        Proposal(request_id=self.id,host_path=self.host_path,plugin_path=self.plugin_path,action=self.action,class_id=self.class_id,snapshot_signature=self.snapshot_signature,expected_policy_revision=self.policy_revision)
        if self.expires_at-self.created_at!=TTL:raise ValueError('Neplatná doba žádosti.')
        if (self.started_at is not None)!=(self.status in ('running','completed','failed','uncertain')):raise ValueError('Neplatné zahájení.')
        if (self.resolved_at is not None)!=(self.status in ('completed','failed','uncertain','expired','rejected')):raise ValueError('Neplatné dokončení.')
        if self.started_at is not None and not self.created_at<=self.started_at<=self.expires_at:raise ValueError('Neplatný čas zahájení.')
        if self.resolved_at is not None and self.resolved_at<(self.started_at or self.created_at):raise ValueError('Neplatný čas dokončení.')
        if (self.result is not None)!=(self.status=='completed') or (self.error_code is not None)!=(self.status=='failed'):raise ValueError('Neplatný výsledek.')
        if self.result and (self.result.snapshot_signature,self.result.action,self.result.class_id)!=(self.snapshot_signature,self.action,self.class_id):raise ValueError('Výsledek neodpovídá žádosti.')
        return self

class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,le=2147483647)


def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_vst3_scan_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def _row(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID žádosti.') from None
    return session.execute(text('SELECT * FROM agent_vst3_scan_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    data=dict(row);raw=data.pop('result_json');data['result']=json.loads(raw) if raw is not None else None
    return Receipt.model_validate(data)
def _expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_vst3_scan_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':now})
    session.execute(text("UPDATE agent_vst3_scan_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':now,'cutoff':now-TIMEOUT})
def lookup(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result

def inspect(data):
    if not vst3_api._scan_lock.acquire(blocking=False):raise HTTPException(409,'Jiný efekt se právě načítá.')
    try:
        try:
            with vst3_api.stage_vst3(data.host_path,data.plugin_path) as snapshot:
                return Inspection(snapshot_signature=snapshot['signature'],files=snapshot['files'],entries=snapshot['entries'],bytes=snapshot['bytes'])
        except Vst3Error:raise HTTPException(409,'Snímek efektu nelze bezpečně připravit.') from None
    finally:vst3_api._scan_lock.release()

def submit(data,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,data.request_id)
    if row:
        result=_view(row)
        if (result.host_path,result.plugin_path,result.action,result.class_id,result.snapshot_signature,result.policy_revision)!=(data.host_path,data.plugin_path,data.action,data.class_id,data.snapshot_signature,data.expected_policy_revision):raise HTTPException(409,'UUID patří jiné žádosti.')
        session.commit();return result
    setting=policy(session)
    if setting['revision']!=data.expected_policy_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status IN ('pending','approved') THEN 1 ELSE 0 END) AS pending FROM agent_vst3_scan_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    now=time.time();status='pending' if setting['mode']=='review' else 'approved'
    session.execute(text('''INSERT INTO agent_vst3_scan_requests(id,host_path,plugin_path,action,class_id,snapshot_signature,policy_revision,status,created_at,expires_at)
      VALUES(:id,:host,:plugin,:action,:class_id,:signature,:revision,:status,:now,:expires)'''),{'id':data.request_id,'host':data.host_path,'plugin':data.plugin_path,'action':data.action,'class_id':data.class_id,'signature':data.snapshot_signature,'revision':setting['revision'],'status':status,'now':now,'expires':now+TTL})
    result=_view(_row(session,data.request_id));session.commit();return result


def execute(identifier,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] in ('running','completed','failed','uncertain'):
        result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='approved' or row['policy_revision']!=setting['revision']:
        raise HTTPException(409,'Žádost nebyla schválena nebo se změnilo pravidlo.')
    if session.execute(text("SELECT 1 FROM agent_vst3_scan_requests WHERE status='running' LIMIT 1")).first():
        raise HTTPException(409,'Jiná agentní kontrola právě probíhá.')
    if not vst3_api._scan_lock.acquire(blocking=False):raise HTTPException(409,'Jiný efekt se právě načítá.')
    try:
        now=time.time()
        if now<row['created_at'] or now>=row['expires_at']:raise HTTPException(409,'Čas žádosti nelze ověřit nebo žádost vypršela.')
        session.execute(text("UPDATE agent_vst3_scan_requests SET status='running',started_at=:now WHERE id=:id AND status='approved'"),{'now':now,'id':identifier})
        session.commit()
        encoded=None;error=None;outcome='failed'
        try:
            if not vst3_api._available():error='unavailable'
            else:
                with vst3_api.stage_vst3(row['host_path'],row['plugin_path']) as snapshot:
                    if not hmac.compare_digest(snapshot['signature'],row['snapshot_signature']):error='changed'
                    else:
                        if row['action']=='classes':
                            data=ScanResult(snapshot_signature=snapshot['signature'],action='classes',class_id=None,classes=vst3_api.scan_vst3_classes(snapshot['host'],snapshot['plugin']),parameters=None)
                        else:
                            data=ScanResult(snapshot_signature=snapshot['signature'],action='parameters',class_id=row['class_id'],classes=None,parameters=vst3_api.scan_vst3_parameters(snapshot['host'],snapshot['plugin'],row['class_id']))
                        encoded=json.dumps(data.model_dump(),ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
                        if len(encoded.encode('utf-8'))>MAX_RESULT:encoded=None;error='storage_limit'
                        else:outcome='completed'
        except (Vst3Error,ValueError,OSError):error='scan_failed'
        except Exception:outcome='uncertain';error=None;encoded=None
        session.execute(text('BEGIN IMMEDIATE'));_expire(session)
        if outcome=='completed':
            used=session.execute(text('SELECT COALESCE(sum(length(CAST(result_json AS BLOB))),0) FROM agent_vst3_scan_requests')).scalar_one()
            if used+len(encoded.encode('utf-8'))>MAX_STORED:outcome='failed';error='storage_limit';encoded=None
        session.execute(text("UPDATE agent_vst3_scan_requests SET status=:status,result_json=:result,error_code=:error,resolved_at=:now WHERE id=:id AND status='running'"),
                        {'status':outcome,'result':encoded,'error':error,'now':max(time.time(),now),'id':identifier})
        result=_view(_row(session,identifier));session.commit();return result
    finally:vst3_api._scan_lock.release()


def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_vst3_scan_policy LIMIT 2').fetchall()
    requests=db.execute('SELECT * FROM agent_vst3_scan_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS:raise ValueError('Too many scan requests')
    revision=0
    if settings:
        item=dict(settings[0]);revision=item['revision']
        if item['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or item['mode'] not in ('direct','review'):raise ValueError('Invalid policy')
    pending=0;running=0;size=0
    for row in requests:
        result=_view(row)
        if result.policy_revision>revision:raise ValueError('Future policy')
        pending+=int(result.status in ('pending','approved'));running+=int(result.status=='running')
        if row['result_json'] is not None:
            size+=len(row['result_json'].encode('utf-8'))
            if len(row['result_json'].encode('utf-8'))>MAX_RESULT:raise ValueError('Result too large')
    if pending>MAX_PENDING or running>1 or size>MAX_STORED:raise ValueError('Too many open scans or results')

@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def write_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:
        if old['revision']>=2147483647:raise HTTPException(409,'Byl dosažen limit verzí pravidla.')
        session.execute(text('''INSERT INTO agent_vst3_scan_policy(id,revision,mode) VALUES(1,:revision,:mode)
          ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
        session.execute(text("UPDATE agent_vst3_scan_requests SET status='expired',resolved_at=MAX(:now,created_at) WHERE status IN ('pending','approved')"),{'now':time.time()})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Receipt])
def list_requests(response:Response,status:Literal['pending','approved','running','completed','failed','uncertain','expired','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    rows=session.execute(text('SELECT * FROM agent_vst3_scan_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()
    result=[_view(row) for row in rows];session.commit();return result
@router.get('/requests/{identifier}',response_model=Receipt)
def request_detail(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Receipt)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved':result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or setting['revision']!=row['policy_revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
    session.execute(text("UPDATE agent_vst3_scan_requests SET status='approved' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Receipt)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla předána.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_vst3_scan_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result
