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
from test_vst3_snapshot_cleanup import orphan

READ='G'*43
DELETE='H'*43

def test_real_mcp_deletes_only_reviewed_synthetic_snapshot(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_VST3_SNAPSHOT_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_VST3_SNAPSHOT_DELETE_TOKEN',DELETE)
    folder=orphan(tmp_path);sibling=orphan(tmp_path,'bbbbbbbb')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='from newsrs import vst3_flatpak\nvst3_flatpak.in_flatpak=lambda:True\nfrom newsrs.main import app\n'
    if os.environ.get('NEWSRS_VST3_DELETE_BROWSER_CONFIRM')=='1':
        bootstrap += "import pathlib\nfrom newsrs.local_ui import mount_web; app.state.desktop_origin="+repr(f'http://127.0.0.1:{ui_port}')+"; mount_web(app,pathlib.Path("+repr(str(backend.parent/'frontend/dist'))+"))\n"
    bootstrap += "import sys,uvicorn\nuvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)\n"
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/vst3-snapshot-delete/policy',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_VST3_SNAPSHOT_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_SNAPSHOT_DELETE_TOKEN':DELETE,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_SNAPSHOT_READ,VST3_SNAPSHOT_DELETE'})
        async def scenario():
            async with Client(params) as mcp:
                observed=await mcp.call_tool('get_vst3_snapshot_delete_context',{'snapshot':{'name':folder.name,'token':'a'*32}})
                assert not observed.is_error and observed.structured_content['name']==folder.name
                identifier=str(uuid4());proposal={'request_id':identifier,'context':observed.structured_content}
                pending=await mcp.call_tool('request_vst3_snapshot_delete',{'request':proposal})
                assert not pending.is_error and pending.structured_content['status']=='pending'
                if os.environ.get('NEWSRS_VST3_DELETE_BROWSER_CONFIRM')=='1':
                    subprocess.run(['node',str(backend.parent/'tools/probes/agent_vst3_snapshot_delete_real_confirm.cjs'),'--isolated-test-server',f'http://127.0.0.1:{ui_port}',identifier,os.environ['NEWSRS_TEST_CHROMIUM']],env=os.environ.copy(),check=True,timeout=60)
                else:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-vst3-snapshot-delete/requests/{identifier}/accept',data=b''),timeout=10):pass
                result=await mcp.call_tool('execute_vst3_snapshot_delete',{'request_id':identifier})
                assert not result.is_error and result.structured_content['status']=='completed' and result.structured_content['removed'] is True
                assert (await mcp.call_tool('execute_vst3_snapshot_delete',{'request_id':identifier})).structured_content['status']=='completed'
                assert (await mcp.call_tool('get_vst3_snapshot_delete_request',{'request_id':identifier})).structured_content['removed'] is True
        asyncio.run(scenario())
        assert not folder.exists() and sibling.exists()
        assert agent.get('/api/v1/vst3-snapshot-delete/policy',headers=auth(DELETE)).status_code==403
        assert agent.post('/api/v1/vst3-snapshot-delete/requests',headers=auth(READ),json={}).status_code==403
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
        local.close();agent.close();engine.dispose()
