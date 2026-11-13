"""Local UI endpoints for reviewing ACE-Step requests and verifying execution."""
from contextlib import contextmanager
import os
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from newsrs import agent_acestep_journal as journal, acestep_settings, acestep_worker, music_api, music_watch_ace
from newsrs.agent_hls_status import _dataset_tag
from newsrs.db import default_database_path
from newsrs.obs_video_apply import _local
from newsrs.yue_worker import WorkerError

router=APIRouter(prefix='/api/v1/agent-acestep-settings',tags=['agent-acestep-settings'])
class Policy(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)
class Dispatch(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)

def _error(call):
    try:return call()
    except (journal.JournalError,acestep_settings.SettingsError,WorkerError,OSError,ValueError):
        raise HTTPException(409,'Žádost, nastavení nebo ověření prostředí nejsou platné či dostupné.') from None

@contextmanager
def _verified(path,tag):
    def guard():
        if _dataset_tag()!=tag: raise journal.JournalError('Dataset changed')
        if os.environ.get('NEWSRS_ACESTEP_ROOT',''): raise journal.JournalError('Environment override')
    guard()
    if path is None:
        yield guard
    elif music_api.external_acestep():
        def check():
            guard()
            if not music_watch_ace.request(default_database_path().parent,'verify_candidate',path): raise journal.JournalError('External verifier unavailable')
            guard()
        check();yield check
    else:
        with acestep_worker.verified_files(acestep_worker.AceRuntime(Path(path))) as files:
            def check():guard();acestep_worker.verify_unchanged(files);guard()
            yield check

@router.get('/settings')
def read_policy(request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    state=_error(journal.read);return {'revision':state.policy_revision,'mode':state.mode}

@router.put('/settings')
def update_policy(data:Policy,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    revision,mode=_error(lambda:journal.set_policy(data.mode,data.expected_revision));return {'revision':revision,'mode':mode}

@router.get('/requests',response_model=list[journal.Receipt])
def read_requests(request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    state=_error(journal.read);return [r for r in state.requests if r.status in ('pending','approved')]

@router.get('/requests/{identifier}',response_model=journal.Receipt)
def request_detail(identifier:str,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return _error(lambda:journal.get(identifier))

@router.post('/requests/{identifier}/accept',response_model=journal.Receipt)
def approve(identifier:str,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return _error(lambda:journal.approve(identifier))

@router.post('/requests/{identifier}/reject',response_model=journal.Receipt)
def reject(identifier:str,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return _error(lambda:journal.reject(identifier))

@router.post('/requests/{identifier}/dispatch',response_model=journal.Receipt)
def dispatch(identifier:str,data:Dispatch,request:Request,response:Response):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return _error(lambda:journal.execute(identifier,lambda path:_verified(path,data.dataset_tag)))
