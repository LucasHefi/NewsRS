import asyncio
import hashlib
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

from newsrs import engine_install
from newsrs.model_catalog import ENGINE_REVISION
from test_agent_audio_api import auth
from test_agent_model_removal_context import setup

READ='X'*43
IMPORT='Y'*43


def test_real_mcp_imports_only_synthetic_pinned_engine(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_ENGINE_IMPORT_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_ENGINE_IMPORT_TOKEN',IMPORT)
    source=tmp_path/'synthetic-source';source.mkdir(mode=0o700);hashes={}
    for name in engine_install.FILES:
        path=source/name;path.write_bytes(('synthetic-'+name).encode());path.chmod(0o700 if name=='yue-synth' else 0o600)
        hashes[name]=hashlib.sha256(path.read_bytes()).hexdigest()
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='from newsrs import music_runtime\nimport pathlib\nmusic_runtime.studio_engine_dir=lambda:pathlib.Path('+repr(str(source))+')\nmusic_runtime.LOCAL_HASHES.update('+repr(hashes)+')\nfrom newsrs.main import app\n'
    if os.environ.get('NEWSRS_ENGINE_BROWSER_CONFIRM')=='1':
        bootstrap += "from newsrs.local_ui import mount_web; app.state.desktop_origin="+repr(f'http://127.0.0.1:{ui_port}')+"; mount_web(app,pathlib.Path("+repr(str(backend.parent/'frontend/dist'))+"));\n"
    bootstrap += "import sys,uvicorn\nuvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)\n"
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),
               subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/engine-import/policy',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_ENGINE_IMPORT_READ_TOKEN':READ,
            'NEWSRS_AGENT_ENGINE_IMPORT_TOKEN':IMPORT,'NEWSRS_MCP_ALLOWED_SCOPES':'ENGINE_IMPORT_READ,ENGINE_IMPORT'})
        async def scenario():
            async with Client(params) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools}=={'get_engine_import_context','get_engine_import_policy',
                    'get_engine_import_request','request_engine_import','execute_engine_import'}
                observed=await mcp.call_tool('get_engine_import_context',{})
                assert not observed.is_error and observed.structured_content['source']=='ready' and observed.structured_content['target']=='absent'
                identifier=str(uuid4());proposal={'request_id':identifier,'context':observed.structured_content}
                pending=await mcp.call_tool('request_engine_import',{'request':proposal})
                assert not pending.is_error and pending.structured_content['status']=='pending'
                if os.environ.get('NEWSRS_ENGINE_BROWSER_CONFIRM')=='1':
                    subprocess.run(['node',str(backend.parent/'tools/probes/agent_engine_import_real_confirm.cjs'),'--isolated-test-server',
                                    f'http://127.0.0.1:{ui_port}',identifier,os.environ['NEWSRS_TEST_CHROMIUM']],env=os.environ.copy(),check=True,timeout=60)
                else:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-engine-import/requests/{identifier}/accept',data=b''),timeout=10):pass
                result=await mcp.call_tool('execute_engine_import',{'request_id':identifier})
                assert not result.is_error and result.structured_content['status']=='completed' and result.structured_content['created'] is True
                assert (await mcp.call_tool('execute_engine_import',{'request_id':identifier})).structured_content['status']=='completed'
                assert (await mcp.call_tool('get_engine_import_request',{'request_id':identifier})).structured_content['created'] is True
        asyncio.run(scenario())
        dest=tmp_path/'engines'/'yue2.cpp'/ENGINE_REVISION
        for name in engine_install.FILES:assert (dest/name).read_bytes()==(source/name).read_bytes()
        assert agent.get('/api/v1/engine-import/policy',headers=auth(IMPORT)).status_code==403
        assert agent.post('/api/v1/engine-import/requests',headers=auth(READ),json={}).status_code==403
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
        local.close();agent.close();engine.dispose()
