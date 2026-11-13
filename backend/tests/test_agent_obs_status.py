import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from test_agent_audio_api import auth, client
from newsrs.obs_status import ObsProblem

STATUS='J'*43
OTHER='K'*43


def sample(age=0):
    return {'checked_at':(datetime.now(timezone.utc)-timedelta(seconds=age)).isoformat(), 'active':True,'reconnecting':False,
            'duration_ms':1000,'output_bytes':100,'skipped_frames':0,'total_frames':20, 'current_scene':'Zkušební',
            'width':1920,'height':1080,'fps_numerator':30,'fps_denominator':1}


def test_obs_status_scope_and_unknown_states(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_OBS_STATUS_TOKEN',STATUS)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_METRICS_TOKEN',OTHER)
    api=client(); url='/api/v1/obs/status'
    assert api.get(url).status_code == 401
    assert api.get(url,headers=auth(OTHER)).status_code == 403
    async def fresh(): return sample()
    monkeypatch.setattr('newsrs.obs_status.get_broker_snapshot',fresh)
    result=api.get(url,headers=auth(STATUS))
    assert result.status_code==200 and result.headers['cache-control']=='private, no-store'
    assert result.json()['state']=='observed' and result.json()['obs']['active'] is True
    assert 'audience' not in result.text and 'delivery' not in result.text
    async def old(): return sample(30)
    monkeypatch.setattr('newsrs.obs_status.get_broker_snapshot',old)
    assert api.get(url,headers=auth(STATUS)).json()=={'state':'unknown','source':'local_obs_broker','reason':'stale','obs':None}
    async def future(): return sample(-10)
    monkeypatch.setattr('newsrs.obs_status.get_broker_snapshot',future)
    assert api.get(url,headers=auth(STATUS)).json()['reason']=='stale'
    async def failure(): raise ObsProblem('broker_unavailable')
    monkeypatch.setattr('newsrs.obs_status.get_broker_snapshot',failure)
    assert api.get(url,headers=auth(STATUS)).json()=={'state':'unknown','source':'local_obs_broker','reason':'broker_unavailable','obs':None}
    async def invalid(): return {**sample(),'active':1}
    monkeypatch.setattr('newsrs.obs_status.get_broker_snapshot',invalid)
    assert api.get(url,headers=auth(STATUS)).json()['reason']=='invalid_response'


def test_real_stdio_mcp_obs_status_with_simulated_broker(tmp_path):
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    bootstrap='''from datetime import datetime, timezone
from newsrs import obs_status
async def snapshot():
 return {'checked_at':datetime.now(timezone.utc).isoformat(),'active':True,'reconnecting':False,'duration_ms':1000,'output_bytes':123,'skipped_frames':0,'total_frames':30,'current_scene':'Test','width':1920,'height':1080,'fps_numerator':30,'fps_denominator':1}
obs_status.get_broker_snapshot=snapshot
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy(); env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_OBS_STATUS_TOKEN=STATUS)
    process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs/status',headers={'Authorization':'Bearer '+STATUS}),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Test service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_STATUS_TOKEN':STATUS,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_STATUS'})
        async def exercise():
            async with Client(params) as mcp:
                assert {t.name for t in (await mcp.list_tools()).tools} == {'get_obs_status'}
                value=await mcp.call_tool('get_obs_status',{})
                assert not value.is_error and value.structured_content['state']=='observed'
                assert value.structured_content['obs']['current_scene']=='Test'
                assert (await mcp.call_tool('get_obs_metrics',{})).is_error
        asyncio.run(exercise())
    finally:
        process.terminate(); stdout,stderr=process.communicate(timeout=10)
    assert STATUS not in stdout+stderr


def test_mcp_rechecks_timestamp_after_transport(monkeypatch):
    from newsrs import mcp_audio_server
    from newsrs.agent_obs_status import StatusView, ObservedObs
    old=StatusView(state='observed', reason=None, obs=ObservedObs.model_validate(sample(60)))
    monkeypatch.setattr(mcp_audio_server, '_json_response', lambda *args: old)
    result=mcp_audio_server.get_obs_status()
    assert result.state == 'unknown' and result.reason == 'stale' and result.obs is None


def test_agent_status_rejects_impossible_frame_counts(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_OBS_STATUS_TOKEN',STATUS)
    async def invalid():return {**sample(),'skipped_frames':21,'total_frames':20}
    monkeypatch.setattr('newsrs.obs_status.get_broker_snapshot',invalid)
    result=client().get('/api/v1/obs/status',headers=auth(STATUS))
    assert result.status_code==200 and result.json()['state']=='unknown' and result.json()['reason']=='invalid_response'


def test_real_mcp_rejects_impossible_observed_frame_counts():
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from threading import Thread
    import json
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            raw=json.dumps({'state':'observed','source':'local_obs_broker','reason':None,'obs':{**sample(),'skipped_frames':21,'total_frames':20}}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(server.server_port),'NEWSRS_AGENT_OBS_STATUS_TOKEN':STATUS,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_STATUS'})
    async def exercise():
        async with Client(params) as mcp:assert (await mcp.call_tool('get_obs_status',{})).is_error
    try:asyncio.run(exercise())
    finally:server.shutdown();server.server_close();thread.join(timeout=5)
