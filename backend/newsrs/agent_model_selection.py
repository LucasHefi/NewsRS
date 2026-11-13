"""Reviewable, atomic agent requests for a verified local YuE2 source."""
from datetime import datetime,timezone
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs import models_api
from newsrs.alert_history import timestamp
from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.local_ui_error import LocalUIError
from newsrs.model_lifecycle import model_operation_lock
from newsrs.models_api import ModelId
from newsrs.music_styles import canonical_id
from newsrs.yue_worker import WorkerError

router=APIRouter(prefix='/api/v1/agent-model-selection',tags=['agent-model-selection'])
MAX_REQUESTS=10000
MAX_PENDING=100
class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    source:Literal['local_studio','managed']
    model:ModelId
    expected_revision:int=Field(ge=0,lt=2147483647)
    _id=field_validator('request_id')(canonical_id)
class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    source:Literal['local_studio','managed']
    model:ModelId
    expected_revision:int=Field(ge=0,lt=2147483647)
    previous_source:Literal['local_studio','managed']
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','accepted','rejected']
    result_revision:int|None=Field(ge=0,le=2147483647)
    created_at:str
    resolved_at:str|None
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if timestamp(self.created_at)!=self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at)!=self.resolved_at):raise ValueError('Invalid timestamp')
        if self.status=='pending' and (self.result_revision is not None or self.resolved_at is not None):raise ValueError('Invalid pending')
        if self.status=='rejected' and (self.result_revision is not None or self.resolved_at is None):raise ValueError('Invalid rejection')
        if self.status=='accepted' and (self.result_revision!=self.expected_revision+int(self.previous_source!=self.source) or self.resolved_at is None):raise ValueError('Invalid result')
        return self
class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)

def now():return timestamp(datetime.now(timezone.utc).isoformat())
def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_model_selection_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def row(session,identifier):return session.execute(text('SELECT * FROM agent_model_selection_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def view(item):return Review.model_validate(dict(item))
def identify(identifier):
    try:return canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
def lookup(identifier,session):
    identify(identifier);item=row(session,identifier)
    if not item:raise HTTPException(404,'Žádost nebyla nalezena.')
    return view(item)
def matches(item,data):return (item['source'],item['model'],item['expected_revision'])==(data.source,data.model,data.expected_revision)
def check_preference(session,data):
    if not models_api._ack(session):raise HTTPException(409,'Nejprve potvrďte seznámení s podmínkami této verze modelu.')
    pref=models_api._preference(session)
    if pref.revision!=data.expected_revision:raise HTTPException(409,'Nastavení zdroje se změnilo.')
    return pref

def _verify_and_apply(identifier,session):
    # Expensive hashing is outside the SQLite write lock. Keep the descriptors
    # and shared model-operation lock until the choice and receipt commit.
    item=row(session,identifier)
    if not item:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':return view(item)
    data=view(item);check_preference(session,data)
    selected_policy=policy(session)
    if item['status']!='pending' or item['policy_revision']!=selected_policy['revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
    session.rollback()
    try:
        with model_operation_lock(default_database_path().parent,exclusive=False):
            runtime=models_api.runtime_for_source(data.source) if data.model=='yue2-3b-q8_0' else models_api.runtime_for_source(data.source,data.model)
            if runtime is None:raise HTTPException(409,'Požadované soubory nebo engine nebyly nalezeny.')
            with models_api.verified_files(runtime) as files:
                models_api.verify_unchanged(files)
                session.execute(text('BEGIN IMMEDIATE'));current=row(session,identifier)
                if current is None:raise HTTPException(404,'Žádost nebyla nalezena.')
                if current['status']=='accepted':result=view(current);session.commit();return result
                setting=policy(session)
                if current['status']!='pending' or current['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
                pref=check_preference(session,data)
                if pref.source!=data.previous_source:raise HTTPException(409,'Zdroj se změnil.')
                models_api.verify_unchanged(files)
                if pref.source!=data.source:pref.source=data.source;pref.revision+=1
                session.flush()
                session.execute(text("UPDATE agent_model_selection_requests SET status='accepted',result_revision=:revision,resolved_at=:now WHERE id=:id AND status='pending'"),{'id':identifier,'revision':pref.revision,'now':now()})
                result=view(row(session,identifier));session.commit();return result
    except (WorkerError,OSError,LocalUIError):raise HTTPException(409,'Soubory nebo zámek modelu nejsou dostupné nebo ověřené.') from None

def submit(data,session):
    session.execute(text('BEGIN IMMEDIATE'));old=row(session,data.request_id)
    if old:
        if not matches(old,data):raise HTTPException(409,'Identifikátor patří jiné žádosti.')
        result=view(old);session.commit()
        # A direct request that died before verification remains recoverable.
        if result.status=='pending' and policy(session)['mode']=='direct' and policy(session)['revision']==result.policy_revision:return _verify_and_apply(data.request_id,session)
        return result
    pref=check_preference(session,data);setting=policy(session)
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending FROM agent_model_selection_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    session.execute(text('''INSERT INTO agent_model_selection_requests(id,source,model,expected_revision,previous_source,policy_revision,status,created_at)
        VALUES(:id,:source,:model,:revision,:previous,:policy,'pending',:now)'''),{'id':data.request_id,'source':data.source,'model':data.model,'revision':data.expected_revision,'previous':pref.source,'policy':setting['revision'],'now':now()})
    result=view(row(session,data.request_id));session.commit()
    if setting['mode']=='direct':return _verify_and_apply(data.request_id,session)
    return result

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_model_selection_policy LIMIT 2').fetchall();items=db.execute('SELECT * FROM agent_model_selection_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(items)>MAX_REQUESTS or sum(row['status']=='pending' for row in items)>MAX_PENDING:raise ValueError('Too many requests')
    revision=0
    if settings:
        setting=dict(settings[0]);revision=setting['revision']
        if setting['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or setting['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    current=db.execute("SELECT revision FROM music_model_preferences WHERE id='main'").fetchone()
    for item in items:
        result=view(item)
        if result.policy_revision>revision or (result.status=='accepted' and (current is None or result.result_revision>current['revision'])):raise ValueError('Invalid request')

@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def write_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:session.execute(text('''INSERT INTO agent_model_selection_policy(id,revision,mode) VALUES(1,:revision,:mode)
        ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','accepted','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [view(item) for item in session.execute(text('SELECT * FROM agent_model_selection_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
@router.get('/requests/{identifier}',response_model=Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    identify(identifier);item=row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':return view(item)
    setting=policy(session)
    if item['status']!='pending' or setting['mode']!='review' or item['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
    return _verify_and_apply(identifier,session)
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    identify(identifier);session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':raise HTTPException(409,'Žádost již byla provedena.')
    if item['status']=='pending':session.execute(text("UPDATE agent_model_selection_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':now()})
    result=view(row(session,identifier));session.commit();return result
