from uuid import uuid4

import httpx
from fastapi import FastAPI,HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_manual_model_transfer as transfer,agent_manual_transfer_cancel as journal,agent_manual_transfer_cancel_api as api,model_downloads
from newsrs.agent_manual_transfer_cancel_schema import STATEMENTS
from newsrs.feeds import session_for_request


class Running:
    def is_alive(self):return True


def setup(tmp_path,monkeypatch):
    engine=create_engine(f'sqlite:///{tmp_path / "cancel.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64);monkeypatch.setattr(api,'_dataset_tag',lambda:'a'*64)
    manager=model_downloads.DownloadManager();manager._thread=Running();manager._operation='download';manager._model='yue2-3b-q8_0'
    monkeypatch.setattr(model_downloads,'manager',manager)
    app=FastAPI();app.include_router(api.router)
    def session():
        with Session(engine) as value:yield value
    app.dependency_overrides[session_for_request]=session
    return engine,manager,TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))


def test_review_and_dispatch_only_the_observed_manual_transfer(tmp_path,monkeypatch):
    engine,manager,client=setup(tmp_path,monkeypatch)
    try:
        observed=transfer.snapshot();request=journal.Proposal(request_id=str(uuid4()),transfer_id=observed.transfer_id,operation=observed.operation,model=observed.model)
        with Session(engine) as session:journal.submit(request,session)
        path=f'/api/v1/agent-manual-transfer-cancel/requests/{request.request_id}'
        observed=client.get(path);assert observed.status_code==200 and observed.json()['status']=='pending' and observed.headers['cache-control']=='private, no-store'
        assert client.get('/api/v1/agent-manual-transfer-cancel/requests/'+str(uuid4())).status_code==404
        assert client.get('/api/v1/agent-manual-transfer-cancel/requests/not-a-uuid').status_code==422
        assert client.post(path+'/accept').json()['status']=='approved'
        with Session(engine) as session:_,nonce=journal.claim(request.request_id,session)
        assert client.post(path+'/dispatch',json={'nonce':'0'*64}).json()['status']=='executing'
        from threading import Event
        manager._cancel=Event()
        result=client.post(path+'/dispatch',json={'nonce':nonce}).json()
        assert result['status']=='completed' and result['result']=='stale' and not manager._cancel.is_set()
        assert client.get(path).json()['result']=='stale'
        assert client.post(path+'/dispatch',json={'nonce':nonce}).json()['result']=='stale'
    finally:client.close();engine.dispose()


def test_lost_response_recovers_signal_without_duplicate(tmp_path,monkeypatch):
    engine,manager,client=setup(tmp_path,monkeypatch);real_client=httpx.Client;calls=[]
    def handler(request):
        if request.url.path.endswith('/context-bridge'):
            result=client.post(request.url.path,content=request.content,headers={'Content-Type':'application/json'})
            return httpx.Response(result.status_code,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(result.content))
        calls.append(1);result=client.post(request.url.path,content=request.content,headers={'Content-Type':'application/json'})
        assert result.json()['result']=='requested'
        raise httpx.ReadError('synthetic disconnect')
    monkeypatch.setattr(api.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    try:
        observed=transfer.snapshot();request=journal.Proposal(request_id=str(uuid4()),transfer_id=observed.transfer_id,operation=observed.operation,model=observed.model)
        with Session(engine) as session:journal.submit(request,session)
        assert client.post(f'/api/v1/agent-manual-transfer-cancel/requests/{request.request_id}/accept').status_code==200
        with Session(engine) as session:result=api.execute(request.request_id,session)
        assert result.result=='requested' and manager._cancel.is_set()
        with Session(engine) as session:assert api.execute(request.request_id,session).status=='completed'
        assert calls==[1]
    finally:client.close();engine.dispose()


def test_policy_write_waits_until_guarded_signal_is_decided(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    engine,manager,client=setup(tmp_path,monkeypatch);entered=Event();release=Event();finished=Event()
    original=transfer.cancel_if_current
    def paused(*args,**kwargs):
        entered.set()
        if not release.wait(5):raise RuntimeError('Timed out')
        return original(*args,**kwargs)
    monkeypatch.setattr(api.manager,'cancel_if_current',paused)
    try:
        observed=transfer.snapshot();request=journal.Proposal(request_id=str(uuid4()),transfer_id=observed.transfer_id,operation=observed.operation,model=observed.model)
        with Session(engine) as session:journal.submit(request,session)
        path=f'/api/v1/agent-manual-transfer-cancel/requests/{request.request_id}'
        assert client.post(path+'/accept').status_code==200
        with Session(engine) as session:_,nonce=journal.claim(request.request_id,session)
        def policy():
            try:
                with Session(engine) as session:
                    try:return journal.set_policy('direct',0,session)
                    except HTTPException as error:
                        if error.status_code==409:return None
                        raise
            finally:finished.set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            operation=pool.submit(client.post,path+'/dispatch',json={'nonce':nonce})
            assert entered.wait(5)
            setting=pool.submit(policy)
            try:assert not finished.wait(.2)
            finally:release.set()
            assert operation.result(timeout=5).json()['result']=='requested'
            result=setting.result(timeout=5)
            assert result is None or result['revision']==1
    finally:release.set();client.close();engine.dispose()


def test_unavailable_ui_does_not_consume_approved_request(tmp_path,monkeypatch):
    import pytest
    engine,manager,client=setup(tmp_path,monkeypatch);real_client=httpx.Client
    monkeypatch.setattr(api.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(lambda _:httpx.Response(403)),**kw))
    try:
        observed=transfer.snapshot();request=journal.Proposal(request_id=str(uuid4()),transfer_id=observed.transfer_id,operation=observed.operation,model=observed.model)
        with Session(engine) as session:journal.submit(request,session)
        assert client.post(f'/api/v1/agent-manual-transfer-cancel/requests/{request.request_id}/accept').status_code==200
        with Session(engine) as session,pytest.raises(HTTPException) as error:api.execute(request.request_id,session)
        assert error.value.status_code==503 and not manager._cancel.is_set()
        with Session(engine) as session:assert journal.lookup(request.request_id,session).status=='approved'
    finally:client.close();engine.dispose()


def test_context_bridge_rejects_stale_or_incoherent_response(tmp_path,monkeypatch):
    import json,time,pytest
    engine,_,client=setup(tmp_path,monkeypatch);real_client=httpx.Client
    try:
        base={'state':'running','transfer_id':'a'*32,'operation':'download','model':'yue2-3b-q8_0','cancel_requested':False,'observed_at':time.time()}
        for body in ({**base,'observed_at':0},{**base,'state':'idle'},{**base,'transfer_id':'invalid'},{**base,'extra':'not-allowed'}):
            def handler(_request):return httpx.Response(200,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(json.dumps(body).encode()))
            monkeypatch.setattr(api.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
            with pytest.raises(HTTPException) as error:api.context()
            assert error.value.status_code==503
    finally:client.close();engine.dispose()
