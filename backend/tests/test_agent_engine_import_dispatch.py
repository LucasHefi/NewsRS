from uuid import uuid4

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_engine_import as journal,agent_engine_import_api as api,agent_engine_import_context as context,engine_install,music_runtime
from newsrs.agent_engine_import_schema import STATEMENTS
from newsrs.feeds import session_for_request
from test_engine_install import installed_fixture


def setup(tmp_path,monkeypatch):
    engine=create_engine(f'sqlite:///{tmp_path / "engine-dispatch.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64);monkeypatch.setattr(api,'_dataset_tag',lambda:'a'*64)
    app=FastAPI();app.include_router(api.router)
    def session():
        with Session(engine) as value:yield value
    app.dependency_overrides[session_for_request]=session
    return engine,TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))


def prepare(engine,client):
    request=journal.Proposal(request_id=str(uuid4()),context=context.snapshot())
    with Session(engine) as session:journal.submit(request,session)
    path=f'/api/v1/agent-engine-import/requests/{request.request_id}'
    assert client.post(path+'/accept').json()['status']=='approved'
    return request,path


def test_changed_source_after_approval_never_publishes(tmp_path,monkeypatch,installed_fixture):
    _,source,_=installed_fixture;engine,client=setup(tmp_path,monkeypatch)
    try:
        request,path=prepare(engine,client)
        observed=client.get(path);assert observed.status_code==200 and observed.json()['status']=='approved' and observed.headers['cache-control']=='private, no-store'
        assert client.get('/api/v1/agent-engine-import/requests/'+str(uuid4())).status_code==404
        assert client.get('/api/v1/agent-engine-import/requests/not-a-uuid').status_code==422
        with Session(engine) as session:_,nonce=journal.claim(request.request_id,session)
        (source/'yue-synth').write_bytes(b'synthetic-changed')
        result=client.post(path+'/dispatch',json={'nonce':nonce}).json()
        assert result['status']=='uncertain' and music_runtime.managed_engine_state()[0]=='absent'
        assert client.get(path).json()['status']=='uncertain'
        assert client.post(path+'/dispatch',json={'nonce':nonce}).json()['status']=='uncertain'
    finally:client.close();engine.dispose()


def test_lost_response_recovers_published_synthetic_engine_without_repeating(tmp_path,monkeypatch,installed_fixture):
    engine,client=setup(tmp_path,monkeypatch);real_client=httpx.Client;calls=[]
    def handler(request):
        result=client.post(request.url.path,content=request.content,headers={'Content-Type':'application/json'})
        if request.url.path.endswith('/context-bridge'):
            return httpx.Response(result.status_code,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(result.content))
        calls.append(1);assert result.json()['created'] is True
        raise httpx.ReadError('synthetic disconnect')
    monkeypatch.setattr(api.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    try:
        request,_=prepare(engine,client)
        with Session(engine) as session:result=api.execute(request.request_id,session)
        assert result.status=='completed' and result.created is True and music_runtime.managed_engine_state()[0]=='present'
        with Session(engine) as session:assert api.execute(request.request_id,session).status=='completed'
        assert calls==[1]
    finally:client.close();engine.dispose()


def test_expired_request_during_copy_cannot_publish(tmp_path,monkeypatch,installed_fixture):
    engine,client=setup(tmp_path,monkeypatch);now=[1000.0];monkeypatch.setattr(journal.time,'time',lambda:now[0])
    original=engine_install._copy_verified;calls=[]
    def slow(source,target,name):
        original(source,target,name);calls.append(name)
        if len(calls)==1:
            now[0]+=journal.UNCERTAIN+1
            with Session(engine) as session:journal.set_policy('direct',0,session)
    monkeypatch.setattr(engine_install,'_copy_verified',slow)
    try:
        request,path=prepare(engine,client)
        with Session(engine) as session:_,nonce=journal.claim(request.request_id,session)
        result=client.post(path+'/dispatch',json={'nonce':nonce}).json()
        assert result['status']=='uncertain' and music_runtime.managed_engine_state()[0]=='absent'
    finally:client.close();engine.dispose()
