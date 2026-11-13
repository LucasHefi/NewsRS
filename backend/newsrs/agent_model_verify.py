"""One-shot, recoverable checks of local pinned YuE2 files."""
import time
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from newsrs import models_api
from newsrs.db import default_database_path
from newsrs.local_ui_error import LocalUIError
from newsrs.model_catalog import REVISION,ENGINE_REVISION
from newsrs.model_lifecycle import model_operation_lock
from newsrs.models_api import ModelId
from newsrs.music_styles import canonical_id
from newsrs.yue_worker import WorkerError

TIMEOUT=1800
MAX_REQUESTS=10000
class RequestInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    source:Literal['local_studio','managed']
    model:ModelId
    _id=field_validator('request_id')(canonical_id)
class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    source:Literal['local_studio','managed']
    model:ModelId
    status:Literal['running','verified','failed','uncertain']
    started_at:float=Field(ge=0,allow_inf_nan=False)
    finished_at:float|None=Field(ge=0,allow_inf_nan=False)
    model_revision:str=Field(pattern=r'^[0-9a-f]{40}$',min_length=40,max_length=40)
    engine_revision:str=Field(pattern=r'^[0-9a-f]{40}$',min_length=40,max_length=40)
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if (self.finished_at is None)!=(self.status=='running') or (self.finished_at is not None and self.finished_at<self.started_at):raise ValueError('Invalid verification status')
        return self

def _id(value):
    try:return canonical_id(value)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_model_verify_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(item):return Receipt.model_validate(dict(item))
def _expire(session):
    stamp=time.time()
    session.execute(text("UPDATE agent_model_verify_requests SET status='uncertain',finished_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':stamp,'cutoff':stamp-TIMEOUT})
def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Kontrola nebyla nalezena.')
    result=_view(item);session.commit();return result

def submit(data,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);previous=_row(session,data.request_id)
    if previous:
        if (previous['source'],previous['model'])!=(data.source,data.model):raise HTTPException(409,'Identifikátor patří jiné kontrole.')
        result=_view(previous);session.commit();return result
    if session.execute(text('SELECT count(*) FROM agent_model_verify_requests')).scalar_one()>=MAX_REQUESTS:raise HTTPException(409,'Historie kontrol je plná.')
    if session.execute(text("SELECT 1 FROM agent_model_verify_requests WHERE status='running' LIMIT 1")).first():raise HTTPException(409,'Jiná kontrola modelu právě probíhá.')
    session.execute(text("INSERT INTO agent_model_verify_requests(id,source,model,model_revision,engine_revision,status,started_at) VALUES(:id,:source,:model,:model_revision,:engine_revision,'running',:now)"),{'id':data.request_id,'source':data.source,'model':data.model,'model_revision':REVISION,'engine_revision':ENGINE_REVISION,'now':time.time()})
    session.commit()
    result='uncertain'
    try:
        with model_operation_lock(default_database_path().parent,exclusive=False):
            runtime=models_api.runtime_for_source(data.source) if data.model=='yue2-3b-q8_0' else models_api.runtime_for_source(data.source,data.model)
            if runtime is None:result='failed'
            elif not models_api._verify_lock.acquire(blocking=False):result='failed'
            else:
                try:
                    with models_api.verified_files(runtime) as files:models_api.verify_unchanged(files)
                    result='verified'
                finally:models_api._verify_lock.release()
    except (WorkerError,OSError,LocalUIError):result='failed'
    except Exception:result='uncertain'
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    session.execute(text("UPDATE agent_model_verify_requests SET status=:status,finished_at=:now WHERE id=:id AND status='running'"),{'id':data.request_id,'status':result,'now':time.time()})
    item=_row(session,data.request_id);receipt=_view(item);session.commit();return receipt

def validate_backup(db):
    items=db.execute('SELECT * FROM agent_model_verify_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(items)>MAX_REQUESTS or sum(x['status']=='running' for x in items)>1:raise ValueError('Too many checks')
    for item in items:_view(item)
