import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from test_agent_audio_api import auth
from test_agent_model_removal_context import setup
READ='J'*43
EXECUTE='K'*43

def test_real_mcp_runs_synthetic_live_check(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_VST3_LIVE_CHECK_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_VST3_LIVE_CHECK_EXECUTE_TOKEN',EXECUTE)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    ui_boot='from newsrs.main import app\n'
    if os.environ.get('NEWSRS_VST3_LIVE_BROWSER_CONFIRM')=='1':
        ui_boot += "import pathlib\nfrom newsrs.local_ui import mount_web; app.state.desktop_origin="+repr(f'http://127.0.0.1:{ui_port}')+"; mount_web(app,pathlib.Path("+repr(str(backend.parent/'frontend/dist'))+"))\n"
    ui_boot += "import sys,uvicorn\nuvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)\n"
    agent_boot='''from contextlib import contextmanager
from newsrs import vst3_api
@contextmanager
def stage(*_):yield {'signature':'b'*64,'host':'synthetic-host','plugin':'synthetic-plugin'}
class Effect:
 def __init__(self,*args,**kwargs):
  assert kwargs['parameters']==[{'id':7,'value':0.25}];self.latency_frames=9
 def __enter__(self):return self
 def __exit__(self,*args):pass
 def process(self,value):
  assert value==bytes(512*4);return value
vst3_api.stage_vst3=stage
vst3_api.Vst3LivePCM=Effect
vst3_api._available=lambda:True
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    processes=[subprocess.Popen([sys.executable,'-c',ui_boot,str(ui_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),subprocess.Popen([sys.executable,'-c',agent_boot,str(agent_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/vst3-live-check/policy',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_VST3_LIVE_CHECK_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_LIVE_CHECK_EXECUTE_TOKEN':EXECUTE,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_LIVE_CHECK_READ,VST3_LIVE_CHECK_EXECUTE'})
        async def scenario():
            async with Client(params) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools}=={'get_vst3_live_check_policy','get_vst3_live_check_request','request_vst3_live_check','execute_vst3_live_check'}
                identifier=str(uuid4());config={'host_path':'/synthetic/host','plugin_path':'/synthetic/plugin','class_id':'A'*32,'snapshot_signature':'b'*64,'parameters':[{'id':7,'value':0.25}],'on_failure':'stop','confirmed':True}
                request={'request_id':identifier,'config':config,'expected_policy_revision':0}
                pending=await mcp.call_tool('request_vst3_live_check',{'request':request})
                assert not pending.is_error and pending.structured_content['status']=='pending'
                if os.environ.get('NEWSRS_VST3_LIVE_BROWSER_CONFIRM')=='1':
                    subprocess.run(['node',str(backend.parent/'tools/probes/agent_vst3_live_check_real_confirm.cjs'),'--isolated-test-server',f'http://127.0.0.1:{ui_port}',identifier,os.environ['NEWSRS_TEST_CHROMIUM']],env=os.environ.copy(),check=True,timeout=60)
                else:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-vst3-live-check/requests/{identifier}/accept',data=b''),timeout=10):pass
                result=await mcp.call_tool('execute_vst3_live_check',{'request_id':identifier})
                assert not result.is_error and result.structured_content['status']=='completed',result
                assert result.structured_content['result']=={'checked':True,'frames':512,'sample_rate':48000,'latency_frames':9}
                assert (await mcp.call_tool('execute_vst3_live_check',{'request_id':identifier})).structured_content==result.structured_content
                assert (await mcp.call_tool('get_vst3_live_check_request',{'request_id':identifier})).structured_content['result']['latency_frames']==9
        asyncio.run(scenario())
        assert agent.get('/api/v1/vst3-live-check/policy',headers=auth(EXECUTE)).status_code==403
        assert agent.post('/api/v1/vst3-live-check/requests',headers=auth(READ),json={}).status_code==403
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
        local.close();agent.close();engine.dispose()
