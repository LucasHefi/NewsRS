import asyncio, json, os, socket, subprocess, sys, time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen
import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import agent_hls_status as hls
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue

TOKEN='h'*43
OTHER='p'*43

def test_scoped_reads_and_fail_closed(tmp_path, monkeypatch):
    _,engine,_,_,ordinary,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_HLS_STATUS_TOKEN',TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN',OTHER)
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT','18765')
    ordinary=TestClient(ordinary.app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
    original=httpx.Client
    def handler(request):
        assert request.url.host=='127.0.0.1' and 'authorization' not in request.headers
        response=ordinary.get(request.url.path)
        return httpx.Response(response.status_code,headers={'content-type':'application/json'},stream=httpx.ByteStream(response.content))
    def factory(**kwargs):
        kwargs['transport']=httpx.MockTransport(handler)
        return original(**kwargs)
    monkeypatch.setattr(hls.httpx,'Client',factory)
    agent=client()
    try:
        path='/api/v1/hls-bridge/status'
        assert agent.get(path,headers=auth(OTHER)).status_code==403
        result=agent.get(path,headers=auth(TOKEN))
        assert result.status_code==200 and result.headers['cache-control']=='private, no-store'
        assert result.json()['status']=='stopped' and 'dataset_tag' not in result.json()
        assert agent.get('/api/v1/hls-bridge/capabilities',headers=auth(OTHER)).status_code==403
        capabilities=agent.get('/api/v1/hls-bridge/capabilities',headers=auth(TOKEN))
        assert capabilities.status_code==200 and capabilities.headers['cache-control']=='private, no-store'
        assert capabilities.json()['observation']['state']=='observed'
        assert type(capabilities.json()['observation']['available']) is bool
        for suffix in ('manifest','live','control','effect-control','effect-status'):
            sample=agent.get('/api/v1/hls-bridge/'+suffix,headers=auth(TOKEN)).json()
            assert sample['bridge']['epoch']==result.json()['epoch']
            assert sample['observation']['state']=='stopped'
        monkeypatch.setattr(hls,'_dataset_tag',lambda:'0'*64)
        assert agent.get(path,headers=auth(TOKEN)).status_code==409
    finally: engine.dispose()

def test_changed_snapshot_and_validation(monkeypatch):
    base=dict(status='stopped',port=None,epoch='a'*32,effect_enabled=None,observed_at=time.time())
    values=iter([hls.Context(**base),hls.Context(**{**base,'epoch':'b'*32})])
    monkeypatch.setattr(hls,'context',lambda:next(values))
    monkeypatch.setattr(hls,'_read',lambda path,model:hls.Manifest(state='stopped'))
    assert hls.manifest().observation.state=='changed'
    with pytest.raises(ValueError): hls.Manifest(state='stopped',revision=1)
    with pytest.raises(ValueError): hls.Context(**{**base,'port':1234})

def test_real_mcp_client_reads_separate_ui_process(tmp_path,monkeypatch):
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    def port():
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
    ui_port,agent_port=port(),port()
    while ui_port==agent_port: agent_port=port()
    backend=Path(__file__).resolve().parents[1]
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_LOCAL_UI_PORT=str(ui_port),NEWSRS_AGENT_HLS_STATUS_TOKEN=TOKEN)
    encoder=tmp_path/'ffmpeg'
    encoder.write_text('#!/usr/bin/python3\nimport sys\nsys.stdin.buffer.read()\nsys.stdout.buffer.write(b"synthetic-ts")\n')
    encoder.chmod(0o700)
    bootstrap="import newsrs.obs_hls_runtime as h; h.verify_ffmpeg=lambda path: True; import uvicorn; uvicorn.run('newsrs.main:app',host='127.0.0.1',port="+str(ui_port)+",proxy_headers=False)"
    commands=[[sys.executable,'-c',bootstrap],[sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers']]
    processes=[subprocess.Popen(command,cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for command in commands]
    try:
        for p,path,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/hls-bridge/status',auth(TOKEN))]:
            for _ in range(150):
                if any(proc.poll() is not None for proc in processes): raise AssertionError('Service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{p}{path}',headers=headers),timeout=1): pass
                    break
                except URLError: time.sleep(.05)
            else: raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_HLS_STATUS_TOKEN':TOKEN,'NEWSRS_MCP_ALLOWED_SCOPES':'HLS_STATUS'})
        async def exercise():
            async with Client(params) as mcp:
                for name in ('get_hls_bridge_status','get_hls_bridge_capabilities','get_hls_bridge_manifest','get_hls_bridge_live','get_hls_bridge_control','get_hls_bridge_effect_control','get_hls_bridge_effect_status'):
                    result=await mcp.call_tool(name,{})
                    assert not result.is_error,result
                    data=result.structured_content
                    assert (data if name=='get_hls_bridge_status' else data['bridge'])['status']=='stopped'
                    if name=='get_hls_bridge_effect_status':assert data['observation']=={'state':'stopped','latency_frames':None,'clipped_samples':None}
                    if name=='get_hls_bridge_capabilities':assert data['observation']['state']=='observed' and type(data['observation']['available']) is bool
                body=json.dumps({'allow_local_clients':True,'ffmpeg_path':str(encoder)}).encode()
                with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/obs/hls-bridge/start',data=body,headers={'Content-Type':'application/json'}),timeout=30): pass
                try:
                    for name in ('get_hls_bridge_status','get_hls_bridge_capabilities','get_hls_bridge_manifest','get_hls_bridge_live','get_hls_bridge_control','get_hls_bridge_effect_control','get_hls_bridge_effect_status'):
                        result=await mcp.call_tool(name,{})
                        assert not result.is_error,result
                        data=result.structured_content
                        assert (data if name=='get_hls_bridge_status' else data['bridge'])['status']=='running'
                finally:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/obs/hls-bridge/stop',data=b''),timeout=30): pass
        asyncio.run(exercise())
    finally:
        for proc in processes: proc.terminate()
        for proc in processes: proc.wait(timeout=10)
        engine.dispose()


def test_control_schema_rejects_inconsistent_snapshots(monkeypatch):
    from uuid import uuid4
    entry=str(uuid4())
    assert hls.Control(state='playing',entry_id=entry,playback_id='a'*32,skip_pending=False).entry_id==entry
    assert hls.EffectControl(state='active',session_id='b'*32,bypassed=False,pending=False).bypassed is False
    with pytest.raises(ValueError): hls.Control(state='playing',entry_id=entry,playback_id='a'*32)
    with pytest.raises(ValueError): hls.Control(state='idle',skip_pending=False)
    with pytest.raises(ValueError): hls.EffectControl(state='active',session_id='b'*32,bypassed=False)
    with pytest.raises(ValueError): hls.EffectControl(state='inactive',pending=False)
    base=dict(status='stopped',port=None,epoch='a'*32,effect_enabled=None,observed_at=time.time())
    values=iter([hls.Context(**base),hls.Context(**{**base,'epoch':'b'*32})])
    monkeypatch.setattr(hls,'context',lambda:next(values))
    monkeypatch.setattr(hls,'_read',lambda path,model:hls.Control(state='idle'))
    assert hls.control().observation.state=='changed'


def test_effect_status_preserves_unknown_values_and_invalidates_changed_bridge(monkeypatch):
    value=hls.EffectStatus(state='active',latency_frames=None,clipped_samples=5)
    assert value.latency_frames is None and value.clipped_samples==5
    assert hls.EffectStatus(state='disabled',latency_frames=0,clipped_samples=0).latency_frames==0
    for invalid in ({'state':'active','latency_frames':None}, {'state':'active','clipped_samples':0}, {'state':'stopped','clipped_samples':0},
                    {'state':'active','latency_frames':True,'clipped_samples':0}, {'state':'active','clipped_samples':2**53}):
        with pytest.raises(ValueError):hls.EffectStatus(**invalid)
    base=dict(status='running',port=12345,epoch='a'*32,effect_enabled=True,observed_at=time.time())
    values=iter([hls.Context(**base),hls.Context(**{**base,'epoch':'b'*32})])
    monkeypatch.setattr(hls,'context',lambda:next(values))
    monkeypatch.setattr(hls,'_read',lambda path,model:value)
    result=hls.effect_status()
    assert result.observation.model_dump()=={'state':'changed','latency_frames':None,'clipped_samples':None}


def test_capabilities_are_validated_and_invalidated_when_bridge_changes(monkeypatch):
    assert hls.LocalCapabilities(available=True,platform='windows').platform=='windows'
    with pytest.raises(ValueError):hls.LocalCapabilities(available=False,platform='windows')
    with pytest.raises(ValueError):hls.LocalCapabilities(available='true')
    with pytest.raises(ValueError):hls.Capabilities(state='observed',available=None)
    base=dict(status='stopped',port=None,epoch='a'*32,effect_enabled=None,observed_at=time.time())
    values=iter([hls.Context(**base),hls.Context(**{**base,'epoch':'b'*32})])
    monkeypatch.setattr(hls,'context',lambda:next(values))
    monkeypatch.setattr(hls,'_read',lambda path,model:hls.LocalCapabilities(available=True))
    result=hls.capabilities()
    assert result.observation.model_dump()=={'state':'changed','available':None,'platform':None}

@pytest.mark.parametrize('function,model,payload',[
    ('manifest',hls.Manifest,{'state':'ready','revision':1,'entries':1}),
    ('live',hls.Live,{'state':'ready','phase':'idle','skipped':0}),
    ('control',hls.Control,{'state':'playing','entry_id':'00000000-0000-4000-8000-000000000001','playback_id':'a'*32,'skip_pending':False}),
    ('effect_control',hls.EffectControl,{'state':'active','session_id':'b'*32,'bypassed':False,'pending':False}),
    ('effect_status',hls.EffectStatus,{'state':'active','latency_frames':0,'clipped_samples':0}),
])
def test_contradictory_bridge_observations_fail_closed(monkeypatch,function,model,payload):
    from fastapi import HTTPException
    stopped=hls.Context(status='stopped',port=None,epoch='a'*32,effect_enabled=None,observed_at=time.time())
    running=hls.Context(status='running',port=12345,epoch='a'*32,effect_enabled=False,observed_at=time.time())
    monkeypatch.setattr(hls,'context',lambda:stopped)
    monkeypatch.setattr(hls,'_read',lambda path,kind:model(**payload))
    with pytest.raises(HTTPException) as error:getattr(hls,function)()
    assert error.value.status_code==503
    monkeypatch.setattr(hls,'context',lambda:running)
    monkeypatch.setattr(hls,'_read',lambda path,kind:model(state='stopped'))
    with pytest.raises(HTTPException) as error:getattr(hls,function)()
    assert error.value.status_code==503


def test_actual_mcp_rejects_contradictory_bridge_response():
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from threading import Thread
    from uuid import uuid4
    observations={
        '/api/v1/hls-bridge/manifest':{'state':'ready','revision':1,'entries':1},
        '/api/v1/hls-bridge/live':{'state':'ready','phase':'idle','skipped':0},
        '/api/v1/hls-bridge/control':{'state':'playing','entry_id':str(uuid4()),'playback_id':'a'*32,'skip_pending':False},
        '/api/v1/hls-bridge/effect-control':{'state':'active','session_id':'b'*32,'bypassed':False,'pending':False},
        '/api/v1/hls-bridge/effect-status':{'state':'active','latency_frames':0,'clipped_samples':0},
    }
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            raw=json.dumps({'bridge':{'status':'stopped','port':None,'epoch':'a'*32,'effect_enabled':None,'observed_at':time.time()},'observation':observations[self.path]}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(server.server_port),'NEWSRS_AGENT_HLS_STATUS_TOKEN':TOKEN,'NEWSRS_MCP_ALLOWED_SCOPES':'HLS_STATUS'})
    async def exercise():
        async with Client(params) as mcp:
            for name in ('get_hls_bridge_manifest','get_hls_bridge_live','get_hls_bridge_control','get_hls_bridge_effect_control','get_hls_bridge_effect_status'):
                result=await mcp.call_tool(name,{})
                assert result.is_error,name
    try:asyncio.run(exercise())
    finally:server.shutdown();server.server_close();thread.join(timeout=5)
