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
import httpx
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import plugin_registry
from test_agent_audio_api import auth,client
from test_lyric_generation import setup_generation
from test_plugin_registry import copy_plugin

READ='K'*43
INSPECT='L'*43
WRITE='M'*43

def test_real_stdio_mcp_plugin_lifecycle(setup_generation,tmp_path,monkeypatch):
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST',raising=False);monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFESTS',raising=False)
    monkeypatch.setenv('NEWSRS_AGENT_PLUGIN_REGISTRY_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_PLUGIN_INSPECT_TOKEN',INSPECT);monkeypatch.setenv('NEWSRS_AGENT_PLUGIN_REGISTRY_WRITE_TOKEN',WRITE)
    manifest=copy_plugin(tmp_path)
    assert client().get('/api/v1/plugin-registry/context',headers=auth(WRITE)).status_code==403
    assert client().post('/api/v1/plugin-registry/inspect',json={'path':str(manifest)},headers=auth(READ)).status_code==403
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    processes=[subprocess.Popen([sys.executable,'-m','uvicorn',app,'--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for app,port in [('newsrs.main:app',ui_port),('newsrs.agent_audio_api:app',agent_port)]]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/plugin-registry/context',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        wrong=httpx.post(f'http://127.0.0.1:{ui_port}/api/v1/agent-plugin-registry/bridge',json={'dataset_tag':'0'*64,'operation':'context','identifier':None,'path':None,'proposal':None},trust_env=False)
        assert wrong.status_code==409
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_PLUGIN_REGISTRY_READ_TOKEN':READ,'NEWSRS_AGENT_PLUGIN_INSPECT_TOKEN':INSPECT,'NEWSRS_AGENT_PLUGIN_REGISTRY_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'PLUGIN_REGISTRY_READ,PLUGIN_INSPECT,PLUGIN_REGISTRY_WRITE'})
        async def scenario():
            async with Client(options) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools}=={'get_plugin_registry_context','inspect_local_text_plugin','get_plugin_registry_request','request_plugin_registry_change','execute_plugin_registry_change'}
                inspection=await mcp.call_tool('inspect_local_text_plugin',{'path':str(manifest)})
                assert not inspection.is_error,inspection
                info=inspection.structured_content;assert info['permissions']==['selected_text']
                state=(await mcp.call_tool('get_plugin_registry_context',{})).structured_content
                assert state['revision'] is None and state['mode']=='review' and state['plugins']==[]
                async def apply(action,revision,info,*,enabled=None,path=None,drop_response=False):
                    data={'request_id':str(uuid4()),'action':action,'plugin_id':info['plugin_id'],'path':path,
                          'version':info['version'] if path else None,'manifest_sha256':info['manifest_sha256'] if path else None,
                          'enabled':enabled,'expected_revision':revision,'expected_policy_revision':0}
                    requested=await mcp.call_tool('request_plugin_registry_change',{'request':data})
                    assert not requested.is_error and requested.structured_content['status']=='pending',requested
                    with urlopen(f'http://127.0.0.1:{ui_port}/api/v1/agent-plugin-registry/requests/{data["request_id"]}',timeout=5) as response:
                        assert json.load(response)==requested.structured_content and response.headers['Cache-Control']=='private, no-store'
                        assert httpx.get(f'http://127.0.0.1:{ui_port}/api/v1/agent-plugin-registry/requests/not-a-uuid',trust_env=False).status_code==409
                        assert httpx.get(f'http://127.0.0.1:{ui_port}/api/v1/agent-plugin-registry/requests/{data["request_id"]}',headers={'X-Forwarded-For':'127.0.0.1'},trust_env=False).status_code==403
                    assert (await mcp.call_tool('execute_plugin_registry_change',{'request_id':data['request_id']})).is_error
                    req=Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-plugin-registry/requests/{data["request_id"]}/accept',data=b'',method='POST')
                    with urlopen(req,timeout=5) as response:assert json.load(response)['status']=='approved'
                    if drop_response:
                        body=b'{}'
                        with socket.create_connection(('127.0.0.1',agent_port),timeout=2) as connection:
                            headers=(f'POST /api/v1/plugin-registry/requests/{data["request_id"]}/execute HTTP/1.1\r\nHost: 127.0.0.1:{agent_port}\r\nAuthorization: Bearer {WRITE}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode();connection.sendall(headers+body)
                        for _ in range(200):
                            done=await mcp.call_tool('get_plugin_registry_request',{'request_id':data['request_id']})
                            if not done.is_error and done.structured_content['status'] in ('completed','uncertain'):break
                            await asyncio.sleep(.05)
                    else:done=await mcp.call_tool('execute_plugin_registry_change',{'request_id':data['request_id']})
                    assert not done.is_error and done.structured_content['status']=='completed',done
                    assert (await mcp.call_tool('execute_plugin_registry_change',{'request_id':data['request_id']})).structured_content==done.structured_content
                    return data['request_id']
                revision=await apply('add',None,info,path=str(manifest),drop_response=True)
                revision=await apply('set_enabled',revision,info,enabled=False)
                assert (await mcp.call_tool('get_plugin_registry_context',{})).structured_content['plugins'][0]['enabled'] is False
                value=json.loads(manifest.read_text());value['version']='2.0.0';manifest.write_text(json.dumps(value))
                info=(await mcp.call_tool('inspect_local_text_plugin',{'path':str(manifest)})).structured_content
                revision=await apply('update',revision,info,path=str(manifest))
                revision=await apply('set_enabled',revision,info,enabled=True)
                await apply('remove',revision,info)
                assert (await mcp.call_tool('get_plugin_registry_context',{})).structured_content['plugins']==[] and manifest.exists()
        asyncio.run(scenario())
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
