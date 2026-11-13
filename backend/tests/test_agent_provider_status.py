import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.error import URLError
from urllib.request import Request, urlopen

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from newsrs import agent_provider_status, provider_credentials
from newsrs.agent_hls_status import _dataset_tag
from newsrs.main import app
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue

TOKEN='K'*43
SECRET='synthetic-secret-never-returned'

def setup(tmp_path,monkeypatch):
    _,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PROVIDER_STATUS_TOKEN',TOKEN)
    return engine,TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234)),client()

class FakeStore:
    def get(self,provider):return SECRET if provider=='openai' else None

def test_local_check_is_scoped_secret_free_and_serialized(tmp_path,monkeypatch):
    engine,ui,api=setup(tmp_path,monkeypatch)
    monkeypatch.setattr(provider_credentials.CredentialStore,'system',lambda:FakeStore())
    data={'dataset_tag':_dataset_tag(),'provider':'openai'}
    try:
        response=ui.post('/api/v1/agent-provider-status/bridge',json=data)
        assert response.status_code==200 and response.json()['present'] is True and SECRET not in response.text
        context=ui.post('/api/v1/agent-provider-status/context-bridge',json=data)
        assert context.status_code==200 and context.json()['state']=='present' and len(context.json()['identity'])==64 and SECRET not in context.text
        assert ui.post('/api/v1/agent-provider-status/bridge',json={**data,'provider':'anthropic'}).json()['present'] is False
        assert ui.post('/api/v1/agent-provider-status/bridge',json={**data,'dataset_tag':'0'*64}).status_code==409
        assert ui.post('/api/v1/agent-provider-status/bridge',json={**data,'provider':'other'}).status_code==422
        assert ui.post('/api/v1/agent-provider-status/bridge',json=data,headers={'Origin':'https://untrusted.example'}).status_code==403
        assert api.post('/api/v1/providers/openai/credential-status').status_code==401
        entered=Event();release=Event()
        class Slow:
            def get(self,provider):entered.set();assert release.wait(10);return SECRET
        monkeypatch.setattr(provider_credentials.CredentialStore,'system',lambda:Slow())
        with ThreadPoolExecutor(max_workers=1) as pool:
            running=pool.submit(ui.post,'/api/v1/agent-provider-status/bridge',json=data)
            assert entered.wait(5)
            try:assert ui.post('/api/v1/agent-provider-status/bridge',json=data).status_code==409
            finally:release.set()
            assert running.result(timeout=5).json()['present'] is True
    finally:ui.close();api.close();engine.dispose()

@pytest.mark.parametrize('body',[
    {'provider':'anthropic','present':True,'observed_at':time.time()},
    {'provider':'openai','present':'true','observed_at':time.time()},
    {'provider':'openai','present':True,'observed_at':0},
    {'provider':'openai','present':True,'observed_at':time.time(),'key':SECRET},
])
def test_bridge_rejects_untrusted_response_without_leaking(tmp_path,monkeypatch,body):
    engine,ui,api=setup(tmp_path,monkeypatch)
    real_client=httpx.Client
    def handler(request):return httpx.Response(200,headers={"Content-Type":"application/json"},stream=httpx.ByteStream(json.dumps(body).encode()))
    monkeypatch.setattr(agent_provider_status.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    try:
        with pytest.raises(HTTPException) as error:agent_provider_status.call('openai')
        assert SECRET not in str(error.value.detail)
    finally:ui.close();api.close();engine.dispose()


@pytest.mark.parametrize('body',[
    {'provider':'anthropic','state':'present','identity':'a'*64,'observed_at':time.time()},
    {'provider':'openai','state':'present','identity':SECRET,'observed_at':time.time()},
    {'provider':'openai','state':'present','identity':'a'*64,'observed_at':0},
    {'provider':'openai','state':'present','identity':'a'*64,'observed_at':time.time(),'key':SECRET},
])
def test_context_bridge_rejects_untrusted_response_without_leaking(tmp_path,monkeypatch,body):
    engine,ui,api=setup(tmp_path,monkeypatch)
    real_client=httpx.Client
    def handler(request):return httpx.Response(200,headers={'Content-Type':'application/json'},stream=httpx.ByteStream(json.dumps(body).encode()))
    monkeypatch.setattr(agent_provider_status.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    try:
        with pytest.raises(HTTPException) as error:agent_provider_status.call_context('openai')
        assert SECRET not in str(error.value.detail)
    finally:ui.close();api.close();engine.dispose()

def test_real_mcp_reads_only_synthetic_keyring_in_local_ui_process(tmp_path,monkeypatch):
    engine,ui,api=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN','J'*43)
    for token in ('J'*43,):assert api.post('/api/v1/providers/openai/credential-status',headers=auth(token)).status_code==403
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='''from newsrs import provider_credentials
class Synthetic:
 def get(self,provider):return 'synthetic-secret-never-returned' if provider=='openai' else None
provider_credentials.CredentialStore.system=lambda:Synthetic()
from newsrs.main import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True),
               subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/jobs',auth('J'*43))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_PROVIDER_STATUS_TOKEN':TOKEN,
            'NEWSRS_MCP_ALLOWED_SCOPES':'PROVIDER_STATUS'})
        async def scenario():
            async with Client(options) as mcp:
                listed={tool.name:tool for tool in (await mcp.list_tools()).tools}
                assert set(listed)=={'check_provider_credential','get_provider_credential_context','get_provider_change_policy','get_provider_change_request','get_provider_change_capabilities'} and listed['check_provider_credential'].annotations.read_only_hint
                for provider,expected in [('openai',True),('anthropic',False)]:
                    result=await mcp.call_tool('check_provider_credential',{'provider':provider})
                    assert not result.is_error and result.structured_content['provider']==provider and result.structured_content['present'] is expected
                    assert SECRET not in str(result.content) and SECRET not in str(result.structured_content)
                    context=await mcp.call_tool('get_provider_credential_context',{'provider':provider})
                    assert not context.is_error and context.structured_content['state']==('present' if expected else 'absent')
                    assert len(context.structured_content['identity'])==64 and SECRET not in str(context.structured_content)
                assert (await mcp.call_tool('check_provider_credential',{'provider':'other'})).is_error
        asyncio.run(scenario())
    finally:
        for process in processes:process.terminate()
        for process in processes:
            stdout,stderr=process.communicate(timeout=10)
            assert SECRET not in stdout+stderr and TOKEN not in stdout+stderr
        ui.close();api.close();engine.dispose()


def test_dataset_switch_during_check_returns_no_observation(tmp_path,monkeypatch):
    engine,ui,api=setup(tmp_path,monkeypatch)
    monkeypatch.setattr(provider_credentials.CredentialStore,'system',lambda:FakeStore())
    tag=_dataset_tag();observations=iter([tag,'f'*64])
    monkeypatch.setattr(agent_provider_status,'_dataset_tag',lambda:next(observations))
    try:
        result=ui.post('/api/v1/agent-provider-status/bridge',json={'dataset_tag':tag,'provider':'openai'})
        assert result.status_code==409 and 'present' not in result.text and SECRET not in result.text
    finally:ui.close();api.close();engine.dispose()
