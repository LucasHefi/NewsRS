from contextlib import contextmanager
from uuid import uuid4
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine,text
from sqlalchemy.orm import Session
from newsrs import agent_vst3_live_check as journal,vst3_api
from newsrs.agent_vst3_live_check_schema import STATEMENTS
from newsrs.live_vst3_config import LiveVst3Config

@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    monkeypatch.setattr(vst3_api,'_available',lambda:True)
    engine=create_engine(f'sqlite:///{tmp_path / "journal.sqlite3"}')
    with engine.begin() as db:
        for statement in STATEMENTS:db.exec_driver_sql(statement)
    @contextmanager
    def stage(*_):yield {'signature':'b'*64,'host':'synthetic-host','plugin':'synthetic-plugin'}
    monkeypatch.setattr(vst3_api,'stage_vst3',stage)
    calls=[]
    class Effect:
        def __init__(self,*args,**kwargs):calls.append((args,kwargs));self.latency_frames=9
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def process(self,value):assert value==bytes(512*4);return value
    monkeypatch.setattr(vst3_api,'Vst3LivePCM',Effect)
    yield engine,calls
    engine.dispose()

def call(engine,fn,*args):
    with Session(engine) as session:return fn(*args,session)

def proposal():
    return journal.Proposal(request_id=str(uuid4()),config=LiveVst3Config(host_path='/synthetic/host',plugin_path='/synthetic/plugin',class_id='A'*32,snapshot_signature='b'*64,confirmed=True),expected_policy_revision=0)

def test_review_one_silent_block_and_replay(setup):
    engine,calls=setup;data=proposal()
    assert call(engine,journal.submit,data).status=='pending'
    assert call(engine,journal.submit,data).status=='pending'
    with pytest.raises(HTTPException):call(engine,journal.submit,data.model_copy(update={'config':data.config.model_copy(update={'class_id':'B'*32})}))
    call(engine,journal.decide,data.request_id,True)
    result=call(engine,journal.execute,data.request_id)
    assert result.status=='completed' and result.result.latency_frames==9 and len(calls)==1
    assert call(engine,journal.execute,data.request_id).status=='completed' and len(calls)==1

def test_changed_snapshot_never_runs_plugin_and_is_uncertain(setup,monkeypatch):
    engine,calls=setup;data=proposal();call(engine,journal.submit,data);call(engine,journal.decide,data.request_id,True)
    @contextmanager
    def changed(*_):yield {'signature':'c'*64,'host':'synthetic-host','plugin':'synthetic-plugin'}
    monkeypatch.setattr(vst3_api,'stage_vst3',changed)
    assert call(engine,journal.execute,data.request_id).status=='uncertain' and not calls
    assert call(engine,journal.execute,data.request_id).status=='uncertain' and not calls

def test_policy_change_invalidates_and_running_expires(setup,monkeypatch):
    engine,_=setup;now=[1000.0];monkeypatch.setattr(journal.time,'time',lambda:now[0]);data=proposal()
    call(engine,journal.submit,data);call(engine,journal.set_policy,'direct',0)
    assert call(engine,journal.lookup,data.request_id).status=='expired'
    newer=journal.Proposal(request_id=str(uuid4()),config=data.config,expected_policy_revision=1);call(engine,journal.submit,newer)
    with engine.begin() as db:db.execute(text("UPDATE agent_vst3_live_check_requests SET status='running',started_at=1000 WHERE id=:id"),{'id':newer.request_id})
    now[0]+=journal.TIMEOUT+1
    assert call(engine,journal.lookup,newer.request_id).status=='uncertain'
    assert call(engine,journal.execute,newer.request_id).status=='uncertain'

def test_local_review_endpoints_and_policy_race(setup):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from newsrs.agent_vst3_live_check_api import router
    from newsrs.feeds import session_for_request
    engine,calls=setup;app=FastAPI();app.include_router(router)
    def session():
        with Session(engine) as value:yield value
    app.dependency_overrides[session_for_request]=session
    with TestClient(app) as client:
        data=proposal();call(engine,journal.submit,data)
        pending=client.get('/api/v1/agent-vst3-live-check/requests').json()
        assert pending[0]['proposal']['config']['parameters']==[]
        detail=f'/api/v1/agent-vst3-live-check/requests/{data.request_id}'
        observed=client.get(detail);assert observed.json()==pending[0] and observed.headers['cache-control']=='private, no-store'
        assert client.get('/api/v1/agent-vst3-live-check/requests/'+str(uuid4())).status_code==404
        assert client.get('/api/v1/agent-vst3-live-check/requests/not-a-uuid').status_code==422
        assert client.post(f'/api/v1/agent-vst3-live-check/requests/{data.request_id}/accept').json()['status']=='approved'
        assert client.put('/api/v1/agent-vst3-live-check/settings',json={'mode':'direct','expected_revision':0}).json()['revision']==1
        assert call(engine,journal.lookup,data.request_id).status=='expired'
        assert client.get(detail).json()['status']=='expired'
        with pytest.raises(HTTPException):call(engine,journal.execute,data.request_id)
        assert calls==[]


def test_effect_failure_and_invalid_result_are_never_retried(setup,monkeypatch):
    engine,calls=setup;data=proposal();call(engine,journal.submit,data);call(engine,journal.decide,data.request_id,True)
    class BadEffect:
        def __init__(self,*_args,**_kwargs):calls.append(1)
        def __enter__(self):return self
        def __exit__(self,*_):pass
        def process(self,_):return b'broken'
    monkeypatch.setattr(vst3_api,'Vst3LivePCM',BadEffect)
    assert call(engine,journal.execute,data.request_id).status=='uncertain'
    assert call(engine,journal.execute,data.request_id).status=='uncertain' and calls==[1]

def test_exact_parameters_are_delivered_and_invalid_confirmation_rejected(setup):
    engine,calls=setup;data=proposal()
    updated={**data.config.model_dump(),'parameters':[{'id':7,'value':0.25}]}
    data=journal.Proposal.model_validate({'request_id':data.request_id,'config':updated,'expected_policy_revision':0})
    with pytest.raises(ValueError):journal.Proposal.model_validate({'request_id':str(uuid4()),'config':{**data.config.model_dump(),'confirmed':False},'expected_policy_revision':0})
    call(engine,journal.submit,data);call(engine,journal.decide,data.request_id,True)
    assert call(engine,journal.execute,data.request_id).status=='completed'
    assert calls[0][1]['parameters']==[{'id':7,'value':0.25}]
