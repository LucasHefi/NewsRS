from uuid import uuid4

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_model_partial_discard as journal,agent_model_partial_discard_api as api,agent_model_partials_context as partials
from newsrs.agent_model_partial_discard_schema import STATEMENTS
from newsrs.feeds import session_for_request
from newsrs.model_catalog import REVISION,files_for_model

MODEL='yue2-3b-q8_0'


def setup(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64);monkeypatch.setattr(api,'_dataset_tag',lambda:'a'*64)
    engine=create_engine(f'sqlite:///{tmp_path / "partial.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    root=tmp_path
    for part in ('models','yue2-gguf',REVISION):root=root/part;root.mkdir(mode=0o700)
    model,vae=files_for_model(MODEL);one=root/(model.name+'.part');two=root/(vae.name+'.part')
    one.write_bytes(b'partial');one.chmod(0o600);two.write_bytes(b'vae');two.chmod(0o600)
    complete=root/model.name;complete.write_bytes(b'finished');complete.chmod(0o600)
    app=FastAPI();app.include_router(api.router)
    def session():
        with Session(engine) as value:yield value
    app.dependency_overrides[session_for_request]=session
    return engine,one,two,complete,TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))


def prepare(engine,client):
    request=journal.Proposal(request_id=str(uuid4()),context=partials.snapshot(MODEL))
    with Session(engine) as session:journal.submit(request,session)
    path=f'/api/v1/agent-model-partial-discard/requests/{request.request_id}'
    assert client.post(path+'/accept').json()['status']=='approved'
    return request,path


def test_changed_set_after_approval_is_not_deleted(tmp_path,monkeypatch):
    engine,one,two,complete,client=setup(tmp_path,monkeypatch)
    try:
        request,path=prepare(engine,client)
        observed=client.get(path);assert observed.status_code==200 and observed.json()['status']=='approved' and observed.headers['cache-control']=='private, no-store'
        assert client.get('/api/v1/agent-model-partial-discard/requests/'+str(uuid4())).status_code==404
        assert client.get('/api/v1/agent-model-partial-discard/requests/not-a-uuid').status_code==422
        with Session(engine) as session:_,nonce=journal.claim(request.request_id,session)
        two.write_bytes(b'changed')
        result=client.post(path+'/dispatch',json={'nonce':nonce}).json()
        assert result['status']=='uncertain' and one.exists() and two.exists() and complete.read_bytes()==b'finished'
        assert client.get(path).json()['status']=='uncertain'
        assert client.post(path+'/dispatch',json={'nonce':nonce}).json()['status']=='uncertain'
    finally:client.close();engine.dispose()


def test_lost_response_recovers_result_without_second_delete(tmp_path,monkeypatch):
    engine,one,two,complete,client=setup(tmp_path,monkeypatch);real_client=httpx.Client;calls=[]
    def handler(request):
        result=client.post(request.url.path,content=request.content,headers={'Content-Type':'application/json'})
        if request.url.path.endswith('/context-bridge'):
            return httpx.Response(result.status_code,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(result.content))
        calls.append(1);assert result.json()['removed_bytes']==10
        raise httpx.ReadError('synthetic disconnect')
    monkeypatch.setattr(api.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    try:
        request,_=prepare(engine,client)
        with Session(engine) as session:result=api.execute(request.request_id,session)
        assert result.status=='completed' and result.removed_bytes==10 and not one.exists() and not two.exists()
        assert complete.read_bytes()==b'finished'
        with Session(engine) as session:assert api.execute(request.request_id,session).status=='completed'
        assert calls==[1]
    finally:client.close();engine.dispose()


def test_partial_unlink_failure_returns_uncertain_and_never_retries(tmp_path,monkeypatch):
    engine,one,two,complete,client=setup(tmp_path,monkeypatch)
    try:
        request,path=prepare(engine,client)
        with Session(engine) as session:_,nonce=journal.claim(request.request_id,session)
        original=partials.os.unlink;calls=[]
        def fail_second(name,*args,**kwargs):
            calls.append(name)
            if len(calls)==2:raise OSError('synthetic failure')
            return original(name,*args,**kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(partials.os,'unlink',fail_second)
            result=client.post(path+'/dispatch',json={'nonce':nonce}).json()
        assert result['status']=='uncertain' and not one.exists() and two.exists() and complete.read_bytes()==b'finished'
        assert client.post(path+'/dispatch',json={'nonce':nonce}).json()['status']=='uncertain' and two.exists()
    finally:client.close();engine.dispose()
