from uuid import uuid4
import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from newsrs import agent_vst3_snapshot_delete as journal,agent_vst3_snapshot_delete_api as api,agent_vst3_snapshot_context as context,vst3_snapshot_cleanup as cleanup
from newsrs.agent_vst3_snapshot_delete_schema import STATEMENTS
from newsrs.feeds import session_for_request
from test_vst3_snapshot_cleanup import setup,orphan


def client_for(tmp_path,monkeypatch):
    engine=create_engine(f'sqlite:///{tmp_path / "dispatch.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64);monkeypatch.setattr(api,'_dataset_tag',lambda:'a'*64)
    app=FastAPI();app.include_router(api.router);app.include_router(context.router)
    def session():
        with Session(engine) as value:yield value
    app.dependency_overrides[session_for_request]=session
    return engine,TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))


def prepare(engine,client,folder):
    proposal=journal.Proposal(request_id=str(uuid4()),context=context.snapshot(context.SnapshotInput(name=folder.name,token='a'*32)))
    with Session(engine) as session:journal.submit(proposal,session)
    path=f'/api/v1/agent-vst3-snapshot-delete/requests/{proposal.request_id}'
    assert client.post(path+'/accept').json()['status']=='approved'
    return proposal,path


def test_changed_copy_after_approval_is_uncertain_and_never_replayed(tmp_path,monkeypatch,setup):
    data,_,_=setup;folder=orphan(data);engine,client=client_for(tmp_path,monkeypatch)
    try:
        proposal,path=prepare(engine,client,folder)
        observed=client.get(path);assert observed.status_code==200 and observed.json()['status']=='approved' and observed.headers['cache-control']=='private, no-store'
        assert client.get('/api/v1/agent-vst3-snapshot-delete/requests/'+str(uuid4())).status_code==404
        assert client.get('/api/v1/agent-vst3-snapshot-delete/requests/not-a-uuid').status_code==422
        with Session(engine) as session:_,nonce=journal.claim(proposal.request_id,session)
        (folder/'vst3-host').write_bytes(b'else')
        result=client.post(path+'/dispatch',json={'nonce':nonce}).json()
        assert result['status']=='uncertain' and folder.exists()
        assert client.get(path).json()['status']=='uncertain'
        assert client.post(path+'/dispatch',json={'nonce':nonce}).json()['status']=='uncertain'
    finally:client.close();engine.dispose()


def test_lost_response_recovers_without_repeating(tmp_path,monkeypatch,setup):
    data,_,_=setup;folder=orphan(data);sibling=orphan(data,'bbbbbbbb');engine,client=client_for(tmp_path,monkeypatch);real=httpx.Client;calls=[]
    def handler(request):
        result=client.post(request.url.path,content=request.content,headers={'Content-Type':'application/json'})
        if request.url.path.endswith('/bridge'):
            return httpx.Response(result.status_code,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(result.content))
        calls.append(1);assert result.json()['removed'] is True
        raise httpx.ReadError('synthetic disconnect')
    monkeypatch.setattr(context,'_dataset_tag',lambda:'a'*64)
    monkeypatch.setattr(api.httpx,'Client',lambda **kw:real(transport=httpx.MockTransport(handler),**kw))
    try:
        proposal,_=prepare(engine,client,folder)
        with Session(engine) as session:result=api.execute(proposal.request_id,session)
        assert result.status=='completed' and result.removed is True and not folder.exists() and sibling.exists()
        with Session(engine) as session:assert api.execute(proposal.request_id,session).status=='completed'
        assert calls==[1]
    finally:client.close();engine.dispose()


def test_partial_failure_is_uncertain(tmp_path,monkeypatch,setup):
    data,_,_=setup;folder=orphan(data);sibling=orphan(data,'bbbbbbbb');engine,client=client_for(tmp_path,monkeypatch)
    def fail(name,*,dir_fd):
        import os
        os.unlink(name+'/vst3-host',dir_fd=dir_fd)
        raise OSError('synthetic partial deletion')
    monkeypatch.setattr(fail,'avoids_symlink_attacks',True,raising=False);monkeypatch.setattr(cleanup.shutil,'rmtree',fail)
    try:
        proposal,path=prepare(engine,client,folder)
        with Session(engine) as session:_,nonce=journal.claim(proposal.request_id,session)
        result=client.post(path+'/dispatch',json={'nonce':nonce}).json()
        assert result['status']=='uncertain' and folder.exists() and not (folder/'vst3-host').exists() and sibling.exists()
        assert client.post(path+'/dispatch',json={'nonce':nonce}).json()['status']=='uncertain'
    finally:client.close();engine.dispose()
