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

from newsrs.model_catalog import REVISION,files_for_model
from test_agent_audio_api import auth
from test_agent_model_removal_context import setup

READ='U'*43
DISCARD='V'*43
MODEL='yue2-3b-q8_0'


def test_real_mcp_discards_only_synthetic_reviewed_partials(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODEL_PARTIAL_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_MODEL_PARTIAL_DISCARD_TOKEN',DISCARD)
    root=tmp_path
    for part in ('models','yue2-gguf',REVISION):root=root/part;root.mkdir(mode=0o700)
    model,vae=files_for_model(MODEL);other,_=files_for_model('yue2-3b-q5_k_m')
    variant=root/(model.name+'.part');shared=root/(vae.name+'.part');other_partial=root/(other.name+'.part');complete=root/model.name
    for path,data in ((variant,b'partial'),(shared,b'vae'),(other_partial,b'other'),(complete,b'finished')):path.write_bytes(data);path.chmod(0o600)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='from newsrs.main import app\n'
    if os.environ.get('NEWSRS_PARTIAL_BROWSER_CONFIRM')=='1':
        bootstrap += "from newsrs.local_ui import mount_web; import pathlib; app.state.desktop_origin="+repr(f'http://127.0.0.1:{ui_port}')+"; mount_web(app,pathlib.Path("+repr(str(backend.parent/'frontend/dist'))+"));\n"
    bootstrap += "import sys,uvicorn\nuvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)\n"
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),
               subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/model-partial-discard/policy',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_MODEL_PARTIAL_READ_TOKEN':READ,
            'NEWSRS_AGENT_MODEL_PARTIAL_DISCARD_TOKEN':DISCARD,'NEWSRS_MCP_ALLOWED_SCOPES':'MODEL_PARTIAL_READ,MODEL_PARTIAL_DISCARD'})
        async def scenario():
            async with Client(params) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools}=={'get_model_partial_context','get_model_partial_discard_policy',
                    'get_model_partial_discard_request','request_model_partial_discard','execute_model_partial_discard'}
                observed=await mcp.call_tool('get_model_partial_context',{'model':MODEL})
                assert not observed.is_error and [x['size_bytes'] for x in observed.structured_content['files']]==[7,3]
                identifier=str(uuid4());proposal={'request_id':identifier,'context':observed.structured_content}
                pending=await mcp.call_tool('request_model_partial_discard',{'request':proposal})
                assert not pending.is_error and pending.structured_content['status']=='pending'
                if os.environ.get('NEWSRS_PARTIAL_BROWSER_CONFIRM')=='1':
                    subprocess.run(['node',str(backend.parent/'tools/probes/agent_model_partial_real_confirm.cjs'),'--isolated-test-server',
                                    f'http://127.0.0.1:{ui_port}',identifier,os.environ['NEWSRS_TEST_CHROMIUM']],env=os.environ.copy(),check=True,timeout=60)
                else:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-model-partial-discard/requests/{identifier}/accept',data=b''),timeout=10):pass
                result=await mcp.call_tool('execute_model_partial_discard',{'request_id':identifier})
                assert not result.is_error and result.structured_content['status']=='completed' and result.structured_content['removed_bytes']==10
                assert (await mcp.call_tool('execute_model_partial_discard',{'request_id':identifier})).structured_content['status']=='completed'
                assert (await mcp.call_tool('get_model_partial_discard_request',{'request_id':identifier})).structured_content['removed_bytes']==10
        asyncio.run(scenario())
        assert not variant.exists() and not shared.exists() and other_partial.read_bytes()==b'other' and complete.read_bytes()==b'finished'
        assert agent.get('/api/v1/model-partial-discard/policy',headers=auth(DISCARD)).status_code==403
        assert agent.post('/api/v1/model-partial-discard/requests',headers=auth(READ),json={}).status_code==403
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
        local.close();agent.close();engine.dispose()
