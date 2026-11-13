"""Reviewed, durable, one-shot agent changes to existing OBS VST2 filters."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest, digest
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs import agent_obs_vst, obs_vst
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.db import default_database_path
from newsrs.music_styles import canonical_id

router=APIRouter(prefix='/api/v1/agent-obs-vst',tags=['agent-obs-vst'])
MAX_REQUESTS=10000
MAX_OPEN=100
TTL=300
_key=secrets.token_bytes(32)
_guard=threading.Lock()
_pending={}


class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    source_name:str
    source_uuid:str
    filter_name:str
    expected_settings_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    expected_index:int=Field(ge=0,le=10000)
    expected_enabled:bool
    expected_stream_active:bool
    expected_recording_active:bool
    enabled:bool
    _ids=field_validator('request_id','source_uuid')(canonical_id)
    _names=field_validator('source_name','filter_name')(agent_obs_vst.name)


class DialogProposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    action:Literal['open_dialog']
    request_id:str
    source_name:str
    source_uuid:str
    expected_stream_active:bool
    expected_recording_active:bool
    _ids=field_validator('request_id','source_uuid')(canonical_id)
    _name=field_validator('source_name')(agent_obs_vst.name)


class Snapshot(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    input_kind:str
    plugin:str|None
    observed_at:str
    _kind=field_validator('input_kind')(agent_obs_vst.name)
    @field_validator('plugin')
    @classmethod
    def plugin_basename(cls,value):
        if value is None:return None
        agent_obs_vst.name(value)
        if '/' in value or '\\' in value:raise ValueError('Invalid plugin')
        return value
    @field_validator('observed_at')
    @classmethod
    def observed(cls,value):
        if timestamp(value)!=value:raise ValueError('Invalid timestamp')
        return value


class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['direct','review']
    expected_revision:int=Field(ge=0,lt=2147483647)


class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    proposal:Proposal|DialogProposal
    snapshot:Snapshot
    policy_revision:int=Field(ge=1,le=2147483647)
    status:Literal['pending','approved','rejected','expired','running','completed','uncertain']
    result:Literal['changed','unchanged','conflict','unsupported','mismatch','requested']|None
    created_at:str
    expires_at:str
    started_at:str|None
    resolved_at:str|None
    @model_validator(mode='after')
    def consistent(self):
        for value in (self.created_at,self.expires_at,self.started_at,self.resolved_at):
            if value is not None and timestamp(value)!=value:raise ValueError('Invalid time')
        created=datetime.fromisoformat(self.created_at.replace('Z','+00:00'))
        observed=datetime.fromisoformat(self.snapshot.observed_at.replace('Z','+00:00'))
        if not -5<=(created-observed).total_seconds()<=35:raise ValueError('Invalid observation time')
        if not 0<(datetime.fromisoformat(self.expires_at.replace('Z','+00:00'))-created).total_seconds()<=TTL:raise ValueError('Invalid expiry')
        if (self.started_at is not None)!=(self.status in ('running','completed','uncertain')):raise ValueError('Invalid start')
        if (self.resolved_at is not None)!=(self.status in ('rejected','expired','completed','uncertain')):raise ValueError('Invalid resolution')
        if (self.result is not None)!=(self.status=='completed'):raise ValueError('Invalid result')
        if isinstance(self.proposal,DialogProposal):
            if self.snapshot.plugin is not None or self.result not in (None,'requested','conflict'):raise ValueError('Invalid dialog result')
        else:
            if self.snapshot.plugin is None or self.result=='requested':raise ValueError('Invalid filter result')
            if (self.result=='changed' and self.proposal.enabled==self.proposal.expected_enabled) or (self.result=='unchanged' and self.proposal.enabled!=self.proposal.expected_enabled):raise ValueError('Invalid result for requested change')
        return self


def _now():return timestamp(datetime.now(timezone.utc).isoformat())
def _id(value):
    try:return canonical_id(value)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None

def _fingerprint(config):
    return digest(_key,(str(config.port)+'\0'+config.password.get_secret_value()).encode('utf-8'),'sha256').hex()
def _dataset(session):
    """Bind the process-local approval to the actual database backing this session."""
    try:
        rows=session.execute(text('PRAGMA database_list')).mappings().all()
        main=[row['file'] for row in rows if row['name']=='main']
        if len(main)!=1:raise ValueError('Invalid database')
        path=main[0]
        actual=Path(path).resolve(strict=True)
        if actual!=default_database_path().resolve(strict=True):raise ValueError('Database changed')
        info=os.stat(actual)
        value=f'{actual}\0{info.st_dev}\0{info.st_ino}'
        return digest(_key,value.encode('utf-8'),'sha256').hex()
    except (OSError,ValueError,UnicodeError,KeyError):raise HTTPException(409,'Datová sada se změnila nebo není dostupná.') from None
def _canonical(value):return json.dumps(value.model_dump(mode='json'),sort_keys=True,separators=(',',':'),ensure_ascii=True)
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_obs_vst_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    return Review(proposal=json.loads(row['input_json']),snapshot=Snapshot.model_validate_json(row['snapshot_json']),
        policy_revision=row['policy_revision'],status=row['status'],result=row['result'],created_at=row['created_at'],
        expires_at=row['expires_at'],started_at=row['started_at'],resolved_at=row['resolved_at'])
def policy(session,action='toggle'):
    table={'toggle':'agent_obs_vst_policy','open_dialog':'agent_obs_vst_dialog_policy'}[action]
    row=session.execute(text(f'SELECT revision,mode FROM {table} WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def _action(proposal):return 'open_dialog' if isinstance(proposal,DialogProposal) else 'toggle'
def _expire(session):
    now=datetime.now(timezone.utc);stamp=timestamp(now.isoformat())
    session.execute(text("UPDATE agent_obs_vst_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':stamp})
    session.execute(text("UPDATE agent_obs_vst_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':stamp,'cutoff':timestamp((now-timedelta(seconds=50)).isoformat())})

def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(row);session.commit();return result


async def submit(data:Proposal|DialogProposal,session:Session):
    encoded=_canonical(data)
    # Replay is checked before contacting OBS; an old result survives outages.
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);dataset=_dataset(session)
    old=_row(session,data.request_id)
    if old is not None:
        if old['input_json']!=encoded:raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    session.commit()
    config=agent_obs_vst.connection();fingerprint=_fingerprint(config)
    observed=await agent_obs_vst.read(agent_obs_vst.InspectInput(source_name=data.source_name,source_uuid=data.source_uuid))
    current=agent_obs_vst.connection()
    if not compare_digest(fingerprint,_fingerprint(current)):raise HTTPException(409,'Připojení OBS se změnilo.')
    if (observed.stream_active,observed.recording_active)!=(data.expected_stream_active,data.expected_recording_active):raise HTTPException(409,'Stav výstupů se změnil.')
    plugin=None
    if isinstance(data,Proposal):
        matching=[item for item in observed.filters if item.name==data.filter_name]
        if len(matching)!=1:raise HTTPException(409,'Filtr se změnil nebo nebyl nalezen.')
        item=matching[0]
        if (item.settings_sha256,item.index,item.enabled)!=(data.expected_settings_sha256,data.expected_index,data.expected_enabled):raise HTTPException(409,'Filtr se změnil.')
        if item.plugin is None:raise HTTPException(409,'Filtr nemá vybraný plugin.')
        plugin=item.plugin
    snap=Snapshot(input_kind=observed.input_kind,plugin=plugin,observed_at=timestamp(observed.observed_at))
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    if not compare_digest(dataset,_dataset(session)):raise HTTPException(409,'Datová sada se během načítání změnila.')
    old=_row(session,data.request_id)
    if old is not None:
        if old['input_json']!=encoded:raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','approved','running') THEN 1 ELSE 0 END) open FROM agent_obs_vst_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['open'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    action=_action(data);setting=policy(session,action)
    if setting['revision']==0:
        table={'toggle':'agent_obs_vst_policy','open_dialog':'agent_obs_vst_dialog_policy'}[action]
        session.execute(text(f"INSERT INTO {table}(id,revision,mode) VALUES(1,1,'review')"));setting={'revision':1,'mode':'review'}
    now=datetime.now(timezone.utc)
    session.execute(text('''INSERT INTO agent_obs_vst_requests(id,input_json,snapshot_json,connection_hash,policy_revision,status,created_at,expires_at)
        VALUES(:id,:input,:snapshot,:connection,:policy,:status,:created,:expires)'''),
        {'id':data.request_id,'input':encoded,'snapshot':_canonical(snap),'connection':fingerprint,'policy':setting['revision'],
         'status':'pending' if setting['mode']=='review' else 'approved','created':timestamp(now.isoformat()),'expires':timestamp((now+timedelta(seconds=TTL)).isoformat())})
    with _guard:
        monotonic=time.monotonic()
        for key in [key for key,value in _pending.items() if value['deadline']<=monotonic]:del _pending[key]
        if len(_pending)>=MAX_OPEN:raise HTTPException(409,'Seznam náhledů je plný.')
        _pending[data.request_id]={'deadline':monotonic+TTL,'input':encoded,'snapshot':_canonical(snap),
                                   'connection':fingerprint,'policy':setting['revision'],'dataset':dataset}
    result=_view(_row(session,data.request_id));session.commit();return result


def claim(identifier,session,action='toggle'):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    view=_view(row)
    if _action(view.proposal)!=action:raise HTTPException(409,'Druh žádosti neodpovídá operaci.')
    if row['status'] in ('running','completed','uncertain'):
        result=_view(row);session.commit();return result,False,None,None
    setting=policy(session,action)
    if row['status']!='approved' or row['policy_revision']!=setting['revision'] or row['expires_at']<=_now():raise HTTPException(409,'Žádost nebyla schválena, vypršela nebo se změnilo pravidlo.')
    if not compare_digest(row['connection_hash'],_fingerprint(agent_obs_vst.connection())):raise HTTPException(409,'Připojení OBS se změnilo; vytvořte novou žádost.')
    with _guard:
        item=_pending.get(identifier)
        if (not item or item['deadline']<=time.monotonic() or item['input']!=row['input_json'] or item['snapshot']!=row['snapshot_json']
                or item['connection']!=row['connection_hash'] or item['policy']!=row['policy_revision']
                or not compare_digest(item['dataset'],_dataset(session))):
            raise HTTPException(409,'Podklad žádosti se změnil nebo vypršel.')
    session.execute(text("UPDATE agent_obs_vst_requests SET status='running',started_at=:now WHERE id=:id"),{'id':identifier,'now':_now()})
    result=_view(_row(session,identifier));session.commit();return result,True,row['connection_hash'],item['dataset']


async def execute(receipt:Review,expected_connection:str):
    config=agent_obs_vst.connection();proposal=receipt.proposal
    if not compare_digest(_fingerprint(config),expected_connection):raise HTTPException(409,'Připojení OBS se změnilo.')
    with _guard:_pending.pop(proposal.request_id,None)
    if isinstance(proposal,DialogProposal):
        data=obs_vst.OpenFiltersInput(port=config.port,password=config.password,source_name=proposal.source_name,source_uuid=proposal.source_uuid,
            expected_source_uuid=None,expected_input_kind=receipt.snapshot.input_kind,expected_stream_active=proposal.expected_stream_active,expected_recording_active=proposal.expected_recording_active,confirmed=True)
    else:
        data=obs_vst.ToggleInput(port=config.port,password=config.password,source_name=proposal.source_name,source_uuid=proposal.source_uuid,
            expected_source_uuid=None,filter_name=proposal.filter_name,expected_settings_sha256=proposal.expected_settings_sha256,
            expected_index=proposal.expected_index,expected_enabled=proposal.expected_enabled,expected_stream_active=proposal.expected_stream_active,
            expected_recording_active=proposal.expected_recording_active,enabled=proposal.enabled,confirmed=True)
    if not obs_vst._lock.acquire(blocking=False):return 'conflict'
    try:
        result=await obs_vst.exchange(data,isinstance(proposal,Proposal),open_filters=isinstance(proposal,DialogProposal))
        outcome=result.get('outcome')
        if outcome=='uncertain':return None
        if outcome not in ('changed','unchanged','conflict','unsupported','mismatch','requested'):return None
        return outcome
    finally:obs_vst._lock.release()


def finish(identifier,result,session):
    if result not in (None,'changed','unchanged','conflict','unsupported','mismatch','requested'):raise ValueError('Invalid result')
    session.execute(text('BEGIN IMMEDIATE'))
    session.execute(text("UPDATE agent_obs_vst_requests SET status=:status,result=:result,resolved_at=:now WHERE id=:id AND status='running'"),
        {'status':'uncertain' if result is None else 'completed','result':result,'now':_now(),'id':identifier})
    row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    value=_view(row);session.commit();return value


def validate_backup(db,include_dialog=True):
    rows=db.execute('SELECT * FROM agent_obs_vst_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    revisions={'toggle':0,'open_dialog':0}
    for action,table in [('toggle','agent_obs_vst_policy'),*([('open_dialog','agent_obs_vst_dialog_policy')] if include_dialog else [])]:
        policies=db.execute(f'SELECT * FROM {table} LIMIT 2').fetchall()
        if len(policies)>1:raise ValueError('Too many policies')
        if policies:
            policy_row=dict(policies[0]);revision=policy_row['revision']
            if policy_row['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or policy_row['mode'] not in ('direct','review'):raise ValueError('Invalid policy')
            revisions[action]=revision
    if len(rows)>MAX_REQUESTS:raise ValueError('Too many requests')
    if sum(row['status'] in ('pending','approved','running') for row in rows)>MAX_OPEN:raise ValueError('Too many open requests')
    for row in rows:
        item=_view(row)
        if item.proposal.request_id!=row['id'] or _canonical(item.proposal)!=row['input_json'] or _canonical(item.snapshot)!=row['snapshot_json'] or item.policy_revision>revisions[_action(item.proposal)] or not re.fullmatch(r'[0-9a-f]{64}',row['connection_hash']):raise ValueError('Invalid request')


@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)


@router.put('/settings')
def update_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_obs_vst_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result


@router.get('/settings/dialog')
def read_dialog_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session,'open_dialog')


@router.put('/settings/dialog')
def update_dialog_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session,'open_dialog')
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_obs_vst_dialog_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session,'open_dialog');session.commit();return result


@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','approved','rejected','expired','running','completed','uncertain']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    result=[_view(row) for row in session.execute(text('SELECT * FROM agent_obs_vst_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()];session.commit();return result


@router.get('/requests/{identifier}',response_model=Review)
def local_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='approved':result=_view(row);session.commit();return result
    setting=policy(session,_action(_view(row).proposal))
    if row['status']!='pending' or setting['mode']!='review' or row['policy_revision']!=setting['revision'] or row['expires_at']<=_now():raise HTTPException(409,'Žádost vypršela nebo se změnilo pravidlo.')
    session.execute(text("UPDATE agent_obs_vst_requests SET status='approved' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result


@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již byla zahájena.')
    if row['status']!='rejected':session.execute(text("UPDATE agent_obs_vst_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':_now()})
    result=_view(_row(session,identifier));session.commit();return result
