import asyncio,json,os,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
import httpx
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError
from newsrs import mcp_audio_server as mcp
from newsrs.agent_stream_history import Page,Revision
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='r'*43
WRITE='w'*43

def setup(tmp_path,monkeypatch):
    _,engine,_,_,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN',WRITE)
    profile=ui.post('/api/v1/stream-profiles',json={'name':'Historie','platform':'custom'}).json()
    for rate in (4000,5000,6000):
        profile=ui.put('/api/v1/stream-profiles/'+profile['id'],json={**profile['draft'],'video_kbps':rate,'expected_revision':profile['revision']}).json()
    return engine,ui,profile

def test_revision_pagination_and_scope(tmp_path,monkeypatch):
    engine,ui,profile=setup(tmp_path,monkeypatch);agent=client();base='/api/v1/stream-profiles/'+profile['id']+'/revisions'
    try:
        assert agent.get(base,headers=auth(WRITE)).status_code==403
        first=agent.get(base+'?limit=2',headers=auth(READ));assert first.status_code==200 and first.headers['cache-control']=='private, no-store'
        first=first.json();assert [x['revision'] for x in first['items']]==[4,3] and first['next_before']==3
        assert agent.get(base+'/1',headers=auth(READ)).json()['draft']['video_kbps']==6000
        newer=ui.put('/api/v1/stream-profiles/'+profile['id'],json={**profile['draft'],'video_kbps':7000,'expected_revision':4});assert newer.json()['revision']==5
        second=agent.get(base+'?limit=2&before=3',headers=auth(READ)).json()
        assert [x['revision'] for x in second['items']]==[2,1] and second['next_before'] is None
        assert agent.get(base+'?before=1',headers=auth(READ)).json()['items']==[]
        assert agent.get(base+'/6',headers=auth(READ)).status_code==404
        assert agent.get('/api/v1/stream-profiles/'+str(uuid4())+'/revisions',headers=auth(READ)).status_code==404
        assert agent.get(base+'?limit=26',headers=auth(READ)).status_code==422
    finally:engine.dispose()

def test_mcp_rejects_forged_cross_profile_page(tmp_path,monkeypatch):
    engine,ui,profile=setup(tmp_path,monkeypatch)
    try:
        p=profile['id'];wrong=str(uuid4());revision={'profile_id':wrong,'revision':1,'created_at':profile['created_at'],'draft':profile['draft']}
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN',READ);original=httpx.Client
        def mock(request):return httpx.Response(200,stream=httpx.ByteStream(json.dumps({'profile_id':wrong,'items':[revision],'next_before':None}).encode()))
        monkeypatch.setattr(mcp.httpx,'Client',lambda **kwargs:original(transport=httpx.MockTransport(mock),**kwargs))
        with pytest.raises(ToolError):mcp.list_stream_profile_revisions(p)
        with pytest.raises(ValueError):Page(profile_id=p,items=[Revision.model_validate(revision)],next_before=None)
    finally:engine.dispose()

def test_real_stdio_mcp_history(tmp_path,monkeypatch):
    engine,ui,profile=setup(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_STREAM_SETTINGS_TOKEN=READ)
    process=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/stream-profiles',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_STREAM_SETTINGS_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'STREAM_SETTINGS'})
        async def scenario():
            async with Client(params) as client:
                page=await client.call_tool('list_stream_profile_revisions',{'profile_id':profile['id'],'limit':2});assert not page.is_error
                data=page.structured_content;assert [x['revision'] for x in data['items']]==[4,3] and data['next_before']==3
                next_page=await client.call_tool('list_stream_profile_revisions',{'profile_id':profile['id'],'limit':2,'before':3});assert not next_page.is_error
                assert [x['revision'] for x in next_page.structured_content['items']]==[2,1]
                item=await client.call_tool('get_stream_profile_revision',{'profile_id':profile['id'],'revision':2});assert not item.is_error
                assert item.structured_content['draft']['video_kbps']==4000
        asyncio.run(scenario())
    finally:process.terminate();process.wait(timeout=10);engine.dispose()
