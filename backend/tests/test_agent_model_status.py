import asyncio,os,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs.agent_model_status import RuntimeStatus,WorkerObservation,fresh
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='m'*43
OTHER='j'*43

def test_runtime_scope_and_unknown_status(tmp_path,monkeypatch):
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODELS_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN',OTHER)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE','external')
    monkeypatch.setattr('newsrs.music_api.observe_external_worker',lambda _: {'state':'unknown','phase':None,'age_seconds':None})
    agent=client()
    try:
        path='/api/v1/models/runtime'
        assert agent.get(path,headers=auth(OTHER)).status_code==403
        response=agent.get(path,headers=auth(READ));assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
        value=response.json();RuntimeStatus.model_validate(value)
        assert value['worker_mode']=='external' and value['external_worker']=={'state':'unknown','phase':None,'age_seconds':None}
        assert len(value['variants'])==3 and value['license_acknowledged'] is False
        assert isinstance(value['preference_revision'],int)
        corrupted={**value,'variants':[dict(v) for v in value['variants']]}
        corrupted['variants'][0]['sha256']='0'*64
        with pytest.raises(ValueError):RuntimeStatus.model_validate(corrupted)
        assert str(tmp_path) not in response.text and READ not in response.text
    finally:engine.dispose()

def test_stale_worker_is_not_reported_recent(monkeypatch,tmp_path):
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODELS_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE','external')
    monkeypatch.setattr('newsrs.music_api.observe_external_worker',lambda _: {'state':'recent','phase':'working','age_seconds':14})
    try:
        sample=RuntimeStatus.model_validate(client().get('/api/v1/models/runtime',headers=auth(READ)).json())
        now=sample.observed_at;monkeypatch.setattr('newsrs.agent_model_status.time.time',lambda:now+2)
        assert fresh(sample).external_worker==WorkerObservation(state='stale',phase=None,age_seconds=None)
        monkeypatch.setattr('newsrs.agent_model_status.time.time',lambda:now+16)
        with pytest.raises(ValueError):fresh(sample)
        with pytest.raises(ValueError):WorkerObservation(state='unknown',phase=None,age_seconds=0)
    finally:engine.dispose()

def test_real_mcp_scope_and_runtime(tmp_path,monkeypatch):
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODELS_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE','local')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/models/runtime',headers=auth(READ)),timeout=2):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_MODELS_READ_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'MODELS_READ'})
        async def scenario():
            async with Client(params) as mcp:
                listed=await mcp.list_tools();assert {tool.name for tool in listed.tools}=={'get_music_runtime_status','get_model_source_policy','get_model_source_request','get_model_verification','get_model_license_request'}
                result=await mcp.call_tool('get_music_runtime_status',{});assert not result.is_error,result
                data=result.structured_content;assert data['worker_mode']=='local' and data['external_worker'] is None and len(data['variants'])==3
        asyncio.run(scenario())
    finally:service.terminate();service.wait(timeout=10);engine.dispose()


def test_saved_acestep_scope_and_real_mcp(tmp_path,monkeypatch):
    from newsrs import acestep_settings
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    ace='a'*43
    monkeypatch.setenv('NEWSRS_AGENT_ACESTEP_SETTINGS_READ_TOKEN',ace)
    monkeypatch.setenv('NEWSRS_AGENT_MODELS_READ_TOKEN',READ)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    path=str(tmp_path/'private-runtime')
    _,token=acestep_settings.save(path,None)
    agent=client();endpoint='/api/v1/models/acestep/saved-settings'
    assert agent.get(endpoint,headers=auth(READ)).status_code==403
    response=agent.get(endpoint,headers=auth(ace))
    assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
    expected={'source':'saved','root':path,'token':token,'effective_runtime_known':False}
    assert response.json()==expected
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}'+endpoint,headers=auth(ace)),timeout=2):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_ACESTEP_SETTINGS_READ_TOKEN':ace,'NEWSRS_MCP_ALLOWED_SCOPES':'ACESTEP_SETTINGS_READ'})
        async def scenario():
            async with Client(params) as mcp:
                assert {tool.name for tool in (await mcp.list_tools()).tools}=={'get_saved_acestep_settings','get_acestep_settings_policy','get_acestep_settings_request'}
                result=await mcp.call_tool('get_saved_acestep_settings',{})
                assert not result.is_error and result.structured_content==expected
        asyncio.run(scenario())
    finally:service.terminate();service.wait(timeout=10);engine.dispose()
