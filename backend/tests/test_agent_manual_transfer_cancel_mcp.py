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

READ='M'*43
CANCEL='N'*43


def test_real_mcp_signals_synthetic_manually_started_transfer(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MANUAL_TRANSFER_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_MANUAL_TRANSFER_CANCEL_TOKEN',CANCEL)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='''import os,sys,uvicorn
from newsrs import model_downloads as m
from newsrs.model_catalog import ModelFile
m.FILES=(ModelFile('synthetic.gguf',1,'a'*64,'test'),)
def synthetic_run(root_fd,lock_fd,cancel,operation,files):
 try:
  with m.manager._guard:m.manager._state='downloading'
  if cancel.wait(60):
   with m.manager._guard:m.manager._state='cancelled'
 finally:os.close(lock_fd);os.close(root_fd)
m.manager._run=synthetic_run
m.manager.start('download','yue2-3b-q8_0')
from newsrs.main import app
@app.get('/fixture/transfer-status')
def fixture_status():return m.manager.status()
'''
    if os.environ.get('NEWSRS_MANUAL_TRANSFER_BROWSER_CONFIRM')=='1':
        bootstrap += "from newsrs.local_ui import mount_web; import pathlib; app.state.desktop_origin="+repr(f'http://127.0.0.1:{ui_port}')+"; mount_web(app,pathlib.Path("+repr(str(backend.parent/'frontend/dist'))+"));\n"
    bootstrap += "uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)\n"
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),
               subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/manual-transfer-cancel/policy',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_MANUAL_TRANSFER_READ_TOKEN':READ,
            'NEWSRS_AGENT_MANUAL_TRANSFER_CANCEL_TOKEN':CANCEL,'NEWSRS_MCP_ALLOWED_SCOPES':'MANUAL_TRANSFER_READ,MANUAL_TRANSFER_CANCEL'})
        async def scenario():
            async with Client(params) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools}=={'get_manual_transfer_context','get_manual_transfer_cancel_policy',
                    'get_manual_transfer_cancel_request','request_manual_transfer_cancel','execute_manual_transfer_cancel'}
                observed=await mcp.call_tool('get_manual_transfer_context',{})
                assert not observed.is_error and observed.structured_content['state']=='running'
                snapshot=observed.structured_content;identifier=str(uuid4())
                proposal={'request_id':identifier,'transfer_id':snapshot['transfer_id'],'operation':snapshot['operation'],'model':snapshot['model']}
                pending=await mcp.call_tool('request_manual_transfer_cancel',{'request':proposal})
                assert not pending.is_error and pending.structured_content['status']=='pending'
                if os.environ.get('NEWSRS_MANUAL_TRANSFER_BROWSER_CONFIRM')=='1':
                    subprocess.run(['node',str(backend.parent/'tools/probes/agent_manual_transfer_real_confirm.cjs'),'--isolated-test-server',
                                    f'http://127.0.0.1:{ui_port}',identifier,os.environ['NEWSRS_TEST_CHROMIUM']],env=os.environ.copy(),check=True,timeout=60)
                else:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-manual-transfer-cancel/requests/{identifier}/accept',data=b''),timeout=10):pass
                result=await mcp.call_tool('execute_manual_transfer_cancel',{'request_id':identifier})
                assert not result.is_error and result.structured_content['result']=='requested'
                assert (await mcp.call_tool('execute_manual_transfer_cancel',{'request_id':identifier})).structured_content['status']=='completed'
                assert (await mcp.call_tool('get_manual_transfer_cancel_request',{'request_id':identifier})).structured_content['result']=='requested'
        asyncio.run(scenario())
        import json
        for _ in range(100):
            with urlopen(f'http://127.0.0.1:{ui_port}/fixture/transfer-status',timeout=2) as response:state=json.load(response)
            if state['state']=='cancelled' and not state['running']:break
            time.sleep(.05)
        else:raise AssertionError('Synthetic transfer did not stop')
        assert agent.get('/api/v1/manual-transfer-cancel/policy',headers=auth(CANCEL)).status_code==403
        assert agent.post('/api/v1/manual-transfer-cancel/requests',headers=auth(READ),json={'request_id':str(uuid4()),'transfer_id':'a'*32,
                          'operation':'download','model':'yue2-3b-q8_0'}).status_code==403
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
        local.close();agent.close();engine.dispose()
