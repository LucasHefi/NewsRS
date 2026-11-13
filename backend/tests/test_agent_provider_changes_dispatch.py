from uuid import uuid4

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from newsrs import agent_provider_changes as journal, agent_provider_credential_context as context
from newsrs.agent_provider_changes_api import router
from newsrs import agent_provider_changes_api as dispatch
from newsrs.agent_provider_changes_schema import STATEMENTS
from newsrs.feeds import session_for_request


class Store:
    value=None
    fail_after_write=False
    def get(self,provider):return self.value
    def put(self,provider,value):
        self.value=value
        if self.fail_after_write:raise RuntimeError('secret backend detail')
    def delete(self,provider):
        if self.value is None:return False
        self.value=None;return True


def setup(tmp_path,monkeypatch):
    engine=create_engine(f'sqlite:///{tmp_path / "provider-changes.sqlite3"}')
    with engine.begin() as connection:
        for statement in STATEMENTS:connection.exec_driver_sql(statement)
    monkeypatch.setattr(journal,'_dataset_tag',lambda:'a'*64)
    monkeypatch.setattr(dispatch,'_dataset_tag',lambda:'a'*64)
    monkeypatch.setenv('NEWSRS_PROVIDER_BRIDGE_SECRET','P'*43)
    store=Store();monkeypatch.setattr(context.CredentialStore,'system',lambda:store)
    app=FastAPI();app.include_router(router)
    def session():
        with Session(engine) as value:yield value
    app.dependency_overrides[session_for_request]=session
    return engine,store,TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))


def prepared(engine):
    request=journal.Proposal(request_id=str(uuid4()),provider='openai',action='save',expected_identity=context.snapshot('openai').identity)
    with Session(engine) as session:journal.submit(request,session)
    return request


def test_one_shot_secret_dispatch_keeps_key_out_of_journal_and_response(tmp_path,monkeypatch):
    engine,store,client=setup(tmp_path,monkeypatch)
    try:
        request=prepared(engine);path=f'/api/v1/agent-provider-changes/requests/{request.request_id}'
        observed=client.get(path);assert observed.status_code==200 and observed.json()['status']=='pending'
        assert observed.headers['cache-control']=='private, no-store'
        assert client.get('/api/v1/agent-provider-changes/requests/not-an-id').status_code==422
        assert client.post(path+'/accept').json()['status']=='approved'
        with Session(engine) as session:_,nonce=journal.claim(request.request_id,session)
        secret='synthetic-provider-key-NOT-REAL'
        assert client.post(path+'/dispatch',json={'nonce':'0'*64,'sealed_key':dispatch._sealed_key(request.request_id,secret)}).json()['status']=='executing'
        assert store.value is None
        sealed=dispatch._sealed_key(request.request_id,secret)
        altered=sealed[:-4]+('A' if sealed[-4]!='A' else 'B')+sealed[-3:]
        denied=client.post(path+'/dispatch',json={'nonce':nonce,'sealed_key':altered})
        assert denied.status_code==400 and secret not in denied.text and store.value is None
        response=client.post(path+'/dispatch',json={'nonce':nonce,'sealed_key':dispatch._sealed_key(request.request_id,secret)})
        assert response.json()['result']=='saved' and secret not in response.text and nonce not in response.text
        observed=client.get(path);assert observed.json()['status']=='completed' and secret not in observed.text and nonce not in observed.text
        assert store.value==secret
        assert client.post(path+'/dispatch',json={'nonce':nonce,'sealed_key':dispatch._sealed_key(request.request_id,'other-synthetic-key')}).json()['status']=='completed'
        assert store.value==secret and secret.encode() not in (tmp_path/'provider-changes.sqlite3').read_bytes()
    finally:client.close();engine.dispose()


def test_failure_after_keyring_side_effect_is_uncertain_and_not_replayed(tmp_path,monkeypatch):
    engine,store,client=setup(tmp_path,monkeypatch)
    try:
        request=prepared(engine);path=f'/api/v1/agent-provider-changes/requests/{request.request_id}'
        assert client.post(path+'/accept').status_code==200
        with Session(engine) as session:_,nonce=journal.claim(request.request_id,session)
        store.fail_after_write=True;secret='synthetic-provider-key-NOT-REAL'
        result=client.post(path+'/dispatch',json={'nonce':nonce,'sealed_key':dispatch._sealed_key(request.request_id,secret)})
        assert result.json()['status']=='uncertain' and secret not in result.text and 'backend detail' not in result.text
        store.fail_after_write=False
        assert client.post(path+'/dispatch',json={'nonce':nonce,'sealed_key':dispatch._sealed_key(request.request_id,'different')}).json()['status']=='uncertain'
        assert store.value==secret
    finally:client.close();engine.dispose()


def test_lost_connection_after_dispatch_recovers_without_sending_twice(tmp_path,monkeypatch):
    engine,store,client=setup(tmp_path,monkeypatch)
    real_client=httpx.Client;calls=[]
    def handler(request):
        if request.method=='GET':return httpx.Response(200,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(b'{"enabled":false}'))
        if request.url.path.endswith('/attest'):
            import json
            payload=json.loads(request.content)
            proof=dispatch._attestation(payload['dataset_tag'],payload['challenge'])
            return httpx.Response(200,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(json.dumps({'proof':proof}).encode()))
        calls.append(1)
        assert b'synthetic-key' not in request.content
        result=client.post(request.url.path,content=request.content,headers={'Content-Type':'application/json'})
        assert result.json()['result']=='saved'
        raise httpx.ReadError('synthetic lost response')
    monkeypatch.setattr(dispatch.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    try:
        request=prepared(engine);path=f'/api/v1/agent-provider-changes/requests/{request.request_id}'
        assert client.post(path+'/accept').status_code==200
        with Session(engine) as session:result=dispatch.execute(request.request_id,'synthetic-key',session)
        assert result.status=='completed' and result.result=='saved' and store.value=='synthetic-key'
        with Session(engine) as session:again=dispatch.execute(request.request_id,'different-key',session)
        assert again.status=='completed' and calls==[1] and store.value=='synthetic-key'
    finally:client.close();engine.dispose()


def test_protected_ui_is_rejected_before_claiming_or_forwarding_key(tmp_path,monkeypatch):
    engine,store,client=setup(tmp_path,monkeypatch)
    real_client=httpx.Client;calls=[]
    def handler(request):
        calls.append((request.method,request.url.path,request.content))
        return httpx.Response(403,json={'detail':'login required'})
    monkeypatch.setattr(dispatch.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    try:
        request=prepared(engine);path=f'/api/v1/agent-provider-changes/requests/{request.request_id}'
        assert client.post(path+'/accept').status_code==200
        from fastapi import HTTPException
        import pytest
        with Session(engine) as session,pytest.raises(HTTPException) as error:dispatch.execute(request.request_id,'synthetic-key',session)
        assert error.value.status_code==503 and 'synthetic-key' not in str(error.value.detail)
        from newsrs.agent_audio_api import agent_provider_change_capabilities
        from fastapi import Response
        assert agent_provider_change_capabilities(Response())=={'direct_delivery_available':False,'protected_login_supported':False}
        with Session(engine) as session:assert journal.lookup(request.request_id,session).status=='approved'
        assert calls==[('GET','/auth/status',b''),('GET','/auth/status',b'')] and store.value is None
    finally:client.close();engine.dispose()


def test_untrusted_loopback_service_never_receives_the_key(tmp_path,monkeypatch):
    engine,store,client=setup(tmp_path,monkeypatch)
    real_client=httpx.Client;payloads=[]
    def handler(request):
        payloads.append(request.content)
        value=b'{"enabled":false}' if request.method=='GET' else b'{"proof":"'+b'0'*64+b'"}'
        return httpx.Response(200,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(value))
    monkeypatch.setattr(dispatch.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    try:
        request=prepared(engine);path=f'/api/v1/agent-provider-changes/requests/{request.request_id}'
        assert client.post(path+'/accept').status_code==200
        from fastapi import HTTPException
        import pytest
        with Session(engine) as session,pytest.raises(HTTPException):dispatch.execute(request.request_id,'synthetic-secret',session)
        with Session(engine) as session:assert journal.lookup(request.request_id,session).status=='approved'
        assert len(payloads)==2 and all(b'synthetic-secret' not in payload for payload in payloads) and store.value is None
    finally:client.close();engine.dispose()


def test_bridge_secret_must_not_reuse_an_agent_token(monkeypatch):
    from fastapi import HTTPException
    import pytest
    monkeypatch.setenv('NEWSRS_PROVIDER_BRIDGE_SECRET','P'*43)
    monkeypatch.setenv('NEWSRS_AGENT_PROVIDER_STATUS_TOKEN','P'*43)
    with pytest.raises(HTTPException) as error:dispatch._bridge_secret()
    assert error.value.status_code==503 and 'P'*43 not in str(error.value.detail)
