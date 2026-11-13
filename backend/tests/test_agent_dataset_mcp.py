import asyncio
import json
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
from newsrs import agent_dataset_journal as journal, dataset_selection
from test_agent_audio_api import auth,client
from test_dataset_selection import restored

READ='H'*43
WRITE='I'*43
CATALOG='J'*43

def test_real_mcp_review_next_launch_and_replay(restored,monkeypatch):
    root,target,_=restored
    monkeypatch.setenv('NEWSRS_AGENT_DATASET_SELECTION_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_DATASET_SELECTION_WRITE_TOKEN',WRITE)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CATALOG_TOKEN',CATALOG)
    assert client().get('/api/v1/dataset-selection/context',headers=auth(WRITE)).status_code==403
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    processes=[subprocess.Popen([sys.executable,'-m','uvicorn',app,'--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for app,port in [('newsrs.main:app',ui_port),('newsrs.agent_audio_api:app',agent_port)]]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/dataset-selection/context',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN':CATALOG,'NEWSRS_AGENT_DATASET_SELECTION_READ_TOKEN':READ,'NEWSRS_AGENT_DATASET_SELECTION_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'DATASET_SELECTION_READ,DATASET_SELECTION_WRITE,BACKUP_CATALOG'})
        import httpx
        wrong=httpx.post(f'http://127.0.0.1:{ui_port}/api/v1/agent-dataset-selection/bridge',json={'dataset_tag':'0'*64,'operation':'context','identifier':None,'proposal':None},trust_env=False)
        assert wrong.status_code==409
        async def scenario():
            async with Client(options) as mcp:
                names={item.name for item in (await mcp.list_tools()).tools}
                assert {'get_dataset_selection_context','get_dataset_selection_request','request_dataset_selection','execute_dataset_selection','list_restored_datasets'}<=names
                catalog=await mcp.call_tool('list_restored_datasets',{})
                assert not catalog.is_error and [entry['id'] for entry in catalog.structured_content['restores']]==[target]
                state=(await mcp.call_tool('get_dataset_selection_context',{})).structured_content
                assert state=={'active':'','next':'','revision':None,'policy_revision':0,'mode':'review'}
                data={'request_id':str(uuid4()),'target':target,'expected_active':'','expected_next':'','expected_revision':None,'expected_policy_revision':0}
                requested=await mcp.call_tool('request_dataset_selection',{'request':data})
                assert not requested.is_error and requested.structured_content['status']=='pending',requested
                with urlopen(f'http://127.0.0.1:{ui_port}/api/v1/agent-dataset-selection/requests/{data["request_id"]}',timeout=5) as response:
                    assert json.load(response)==requested.structured_content and response.headers['Cache-Control']=='private, no-store'
                    assert httpx.get(f'http://127.0.0.1:{ui_port}/api/v1/agent-dataset-selection/requests/not-a-uuid',trust_env=False).status_code==409
                    assert httpx.get(f'http://127.0.0.1:{ui_port}/api/v1/agent-dataset-selection/requests/{data["request_id"]}',headers={'X-Forwarded-For':'127.0.0.1'},trust_env=False).status_code==403
                assert (await mcp.call_tool('execute_dataset_selection',{'request_id':data['request_id']})).is_error
                assert dataset_selection.selection_state()['next']==''
                req=Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-dataset-selection/requests/{data["request_id"]}/accept',data=b'',method='POST')
                with urlopen(req,timeout=5) as response:approved=json.load(response)
                assert approved['status']=='approved' and dataset_selection.selection_state()['next']==''
                done=await mcp.call_tool('execute_dataset_selection',{'request_id':data['request_id']})
                assert not done.is_error and done.structured_content['status']=='completed',done
                assert (await mcp.call_tool('get_dataset_selection_request',{'request_id':data['request_id']})).structured_content==done.structured_content
                assert (await mcp.call_tool('execute_dataset_selection',{'request_id':data['request_id']})).structured_content==done.structured_content
                current=dataset_selection.selection_state()
                assert current['active']=='' and current['next']=='restores/'+target and current['revision']==data['request_id']
        asyncio.run(scenario())
        # Only a fresh launcher adopts the selection; the UI process above
        # retains its original database for its lifetime.
        launched=subprocess.run([sys.executable,'-c','from newsrs.dataset_selection import configure_launcher; from newsrs.db import default_database_path; configure_launcher(); print(default_database_path())'],
                                cwd=backend,env={**env,'NEWSRS_DATA_DIR':str(root)},capture_output=True,text=True,timeout=15)
        assert launched.returncode==0,launched.stderr
        assert Path(launched.stdout.strip())==root/'restores'/target/'newsrs.sqlite3'
        with urlopen(f'http://127.0.0.1:{ui_port}/api/v1/feeds',timeout=5) as response:
            assert len(json.load(response))==2
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
