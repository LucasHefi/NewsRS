from hashlib import sha256
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.agent_local_m3u import Export

M3U='m'*43
PLAYLIST='p'*43

def setup(tmp_path,monkeypatch):
    db,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_M3U_TOKEN',M3U);monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN',PLAYLIST)
    artifact=make_track(tmp_path,queue,spec,'agent-m3u');ui.post(f'/api/v1/tracks/{artifact}/decisions',json={'decision':'approved','expected_sequence':0})
    entry=ui.post('/api/v1/playlist/entries',json={'artifact_id':artifact,'expected_revision':0}).json()['entries'][0]['id']
    return db,engine,ui,client(),entry

def streamed(status,body,content_type='audio/x-mpegurl'):
    return httpx.Response(status,headers={'content-type':content_type},stream=httpx.ByteStream(body))

def mock_ui(monkeypatch,handler):
    original=httpx.Client
    def factory(**kwargs):
        kwargs['transport']=httpx.MockTransport(handler)
        return original(**kwargs)
    monkeypatch.setattr('newsrs.agent_local_m3u.httpx.Client',factory)

def test_scope_server_validation_and_snapshot(tmp_path,monkeypatch):
    _,engine,ui,agent,entry=setup(tmp_path,monkeypatch)
    try:
        path='/api/v1/playlist/local-export';assert agent.get(path,headers=auth(PLAYLIST)).status_code==403
        monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT','18765')
        local=TestClient(ui.app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
        body=local.get('/api/v1/playlist/local.m3u').content
        seen=[]
        def serve(request):
            seen.append(request);return streamed(200,body,'audio/x-mpegurl; charset=utf-8')
        mock_ui(monkeypatch,serve)
        result=agent.get(path,headers=auth(M3U));assert result.status_code==200 and result.headers['cache-control']=='private, no-store'
        data=result.json();assert data['revision']==1 and data['entries']==1 and data['port']==18765
        assert data['sha256']==sha256(data['content'].encode()).hexdigest()
        assert data['content']==f'#EXTM3U\n#EXTINF:1,NewsRS 1\nhttp://127.0.0.1:18765/api/v1/playlist/entries/{entry}/audio\n'
        assert len(seen)==1 and 'authorization' not in seen[0].headers and seen[0].url.host=='127.0.0.1'
        Export.model_validate(data)
        forged={**data,'content':data['content'].replace('127.0.0.1','example.org')}
        forged['sha256']=sha256(forged['content'].encode()).hexdigest()
        with pytest.raises(ValueError):Export.model_validate(forged)
        assert ui.post('/api/v1/tracks/'+ui.get('/api/v1/playlist').json()['entries'][0]['artifact_id']+'/decisions',json={'decision':'rejected','expected_sequence':1}).status_code==201
        assert agent.get(path,headers=auth(M3U)).status_code==409
    finally:engine.dispose()

@pytest.mark.parametrize('status,content,content_type',[(200,b'#EXTM3U\n','audio/x-mpegurl'),(401,b'', 'application/json'),(302,b'', 'audio/x-mpegurl'),(200,b'x'*160001,'audio/x-mpegurl'),(200,b'wrong','text/plain')])
def test_fails_closed_for_wrong_or_unavailable_ui(tmp_path,monkeypatch,status,content,content_type):
    _,engine,ui,agent,_=setup(tmp_path,monkeypatch)
    try:
        mock_ui(monkeypatch,lambda req:streamed(status,content,content_type))
        assert agent.get('/api/v1/playlist/local-export',headers=auth(M3U)).status_code==409
    finally:engine.dispose()

def test_rechecks_library_after_ui_read(tmp_path,monkeypatch):
    _,engine,ui,agent,entry=setup(tmp_path,monkeypatch)
    try:
        local=TestClient(ui.app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
        body=local.get('/api/v1/playlist/local.m3u').content
        def changed(request):
            assert ui.post('/api/v1/playlist/entries/'+entry+'/remove',json={'expected_revision':1}).status_code==200
            return streamed(200,body)
        mock_ui(monkeypatch,changed)
        assert agent.get('/api/v1/playlist/local-export',headers=auth(M3U)).status_code==409
    finally:engine.dispose()

def test_real_mcp_export_and_vlc_requests_audio(tmp_path,monkeypatch):
    import asyncio,os,shutil,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,ui,agent,entry=setup(tmp_path,monkeypatch)
    def port():
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
    ui_port=port();agent_port=port()
    while agent_port==ui_port:agent_port=port()
    backend=Path(__file__).resolve().parents[1]
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_LOCAL_UI_PORT=str(ui_port))
    web=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.main:app','--host','127.0.0.1','--port',str(ui_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers','--no-access-log'],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(150):
            if web.poll() is not None or service.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(f'http://127.0.0.1:{ui_port}/api/v1/health',timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('UI service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_LOCAL_M3U_TOKEN':M3U,'NEWSRS_MCP_ALLOWED_SCOPES':'LOCAL_M3U'})
        async def exercise():
            async with Client(params) as mcp:
                result=await mcp.call_tool('export_local_m3u',{})
                assert not result.is_error
                output=result.structured_content
                assert output['entries']==1 and output['port']==ui_port and output['revision']==1
                assert f'127.0.0.1:{ui_port}/api/v1/playlist/entries/{entry}/audio' in output['content']
                return output['content']
        for _ in range(100):
            if service.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{agent_port}/api/v1/playlist/local-export',headers=auth(M3U)),timeout=2):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service did not start')
        content=asyncio.run(exercise())
        playlist=tmp_path/'synthetic.m3u';playlist.write_text(content,encoding='utf-8')
        if shutil.which('cvlc'):
            vlc=subprocess.run(['cvlc','--intf','dummy','--aout','dummy','--no-video','--play-and-exit',str(playlist)],cwd=tmp_path,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=25)
            assert vlc.returncode==0
    finally:
        service.terminate();web.terminate();out,err=service.communicate(timeout=10);webout,weberr=web.communicate(timeout=10);engine.dispose()
    assert M3U not in out+err+webout+weberr
    if shutil.which('cvlc'):assert f'/api/v1/playlist/entries/{entry}/audio' in webout

@pytest.mark.parametrize('port',['0','65536','+1',' 18765','localhost',''])
def test_rejects_invalid_configured_ui_port(tmp_path,monkeypatch,port):
    _,engine,ui,agent,_=setup(tmp_path,monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',port)
        assert agent.get('/api/v1/playlist/local-export',headers=auth(M3U)).status_code==503
    finally:engine.dispose()

def test_audio_bytes_are_checked_when_opened_not_by_m3u_listing(tmp_path,monkeypatch):
    _,engine,ui,agent,entry=setup(tmp_path,monkeypatch)
    try:
        local=TestClient(ui.app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
        artifact=ui.get('/api/v1/playlist').json()['entries'][0]['artifact_id'];path=tmp_path/'music-artifacts'/f'{artifact}.wav'
        raw=path.read_bytes();path.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        body=local.get('/api/v1/playlist/local.m3u').content
        mock_ui(monkeypatch,lambda req:streamed(200,body))
        assert agent.get('/api/v1/playlist/local-export',headers=auth(M3U)).status_code==200
        assert local.get('/api/v1/playlist/entries/'+entry+'/audio').status_code==409
    finally:engine.dispose()
