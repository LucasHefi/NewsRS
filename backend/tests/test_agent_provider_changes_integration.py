import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from test_agent_audio_api import auth
from test_agent_model_removal_context import setup

READ,SAVE,DELETE='K'*43,'S'*43,'D'*43
SECRET='synthetic-provider-key-NEVER-REAL'


def test_openapi_exposes_secret_input_as_write_only():
    from newsrs.agent_audio_api import app
    paths=app.openapi()['paths']
    schema=paths['/api/v1/provider-changes/{identifier}/save']['post']['requestBody']['content']['application/json']['schema']
    assert schema['required']==['key'] and schema['properties']['key']['writeOnly'] is True
    assert 'key' not in paths['/api/v1/provider-changes/save']['post']['requestBody']['content']['application/json']['schema']['properties']
    ids=[operation['operationId'] for methods in paths.values() for operation in methods.values() if isinstance(operation,dict) and 'operationId' in operation]
    assert len(ids)==len(set(ids))
    for path in ('/api/v1/tracks/{artifact_id}/audio','/api/v1/playlist/entries/{entry_id}/audio','/api/v1/visual/assets/{asset_id}/content'):
        assert {'get','head'}<=set(paths[path])


def test_real_mcp_saves_and_deletes_synthetic_key_without_exposing_it(tmp_path,monkeypatch,capfd):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    for name,value in [('STATUS',READ),('CREDENTIAL_SAVE',SAVE),('CREDENTIAL_DELETE',DELETE)]:
        monkeypatch.setenv('NEWSRS_AGENT_PROVIDER_'+name+'_TOKEN',value)
    monkeypatch.setenv('NEWSRS_PROVIDER_BRIDGE_SECRET','P'*43)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='''from newsrs import provider_credentials
class Synthetic:
 def __init__(self):self.values={}
 def get(self,provider):return self.values.get(provider)
 def put(self,provider,value):self.values[provider]=value
 def delete(self,provider):return self.values.pop(provider,None) is not None
store=Synthetic();provider_credentials.CredentialStore.system=lambda:store
from newsrs.main import app
'''
    if os.environ.get('NEWSRS_PROVIDER_BROWSER_CONFIRM')=='1':
        bootstrap += "from newsrs.local_ui import mount_web; import pathlib; app.state.desktop_origin="+repr(f'http://127.0.0.1:{ui_port}')+"; mount_web(app,pathlib.Path("+repr(str(backend.parent/'frontend/dist'))+"));\n"
    bootstrap += "import sys,uvicorn\nuvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)\n"
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True),
               subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/provider-changes/policy/save',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_PROVIDER_STATUS_TOKEN':READ,
            'NEWSRS_AGENT_PROVIDER_CREDENTIAL_SAVE_TOKEN':SAVE,'NEWSRS_AGENT_PROVIDER_CREDENTIAL_DELETE_TOKEN':DELETE,
            'NEWSRS_MCP_ALLOWED_SCOPES':'PROVIDER_STATUS,PROVIDER_CREDENTIAL_SAVE,PROVIDER_CREDENTIAL_DELETE'})
        async def scenario():
            async with Client(params) as mcp:
                available={x.name for x in (await mcp.list_tools()).tools}
                assert {'get_provider_credential_context','request_provider_credential_save','execute_provider_credential_save',
                        'request_provider_credential_delete','execute_provider_credential_delete','get_provider_change_request'}<=available
                capability=await mcp.call_tool('get_provider_change_capabilities',{})
                assert not capability.is_error and capability.structured_content=={'direct_delivery_available':True,'protected_login_supported':False}
                first=(await mcp.call_tool('get_provider_credential_context',{'provider':'openai'})).structured_content
                assert first['state']=='absent'
                save_id=str(uuid4());proposal={'request_id':save_id,'provider':'openai','action':'save','expected_identity':first['identity']}
                bad=await mcp.call_tool('request_provider_credential_save',{'request':{**proposal,'key':SECRET}})
                assert bad.is_error and SECRET not in str(bad.content)
                bad_identity=await mcp.call_tool('request_provider_credential_save',{'request':{**proposal,'expected_identity':SECRET}})
                assert bad_identity.is_error and SECRET not in str(bad_identity.content)
                pending=await mcp.call_tool('request_provider_credential_save',{'request':proposal})
                assert not pending.is_error and pending.structured_content['status']=='pending'
                assert (await mcp.call_tool('get_provider_change_request',{'request_id':save_id})).structured_content==pending.structured_content
                if os.environ.get('NEWSRS_PROVIDER_BROWSER_CONFIRM')=='1':
                    subprocess.run(['node',str(backend.parent/'tools/probes/agent_provider_changes_real_confirm.cjs'),'--isolated-test-server',
                                    f'http://127.0.0.1:{ui_port}',save_id,os.environ['NEWSRS_TEST_CHROMIUM']],env=os.environ.copy(),check=True,timeout=60)
                else:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-provider-changes/requests/{save_id}/accept',data=b''),timeout=10):pass
                saved=await mcp.call_tool('execute_provider_credential_save',{'request_id':save_id,'key':SECRET})
                assert not saved.is_error and saved.structured_content['result']=='saved' and SECRET not in str(saved.content)
                assert (await mcp.call_tool('get_provider_change_request',{'request_id':save_id})).structured_content==saved.structured_content
                repeat=await mcp.call_tool('execute_provider_credential_save',{'request_id':save_id,'key':'different-synthetic-key'})
                assert repeat.structured_content['status']=='completed'
                current=(await mcp.call_tool('get_provider_credential_context',{'provider':'openai'})).structured_content
                assert current['state']=='present' and current['identity']!=first['identity']
                delete_id=str(uuid4());delete={'request_id':delete_id,'provider':'openai','action':'delete','expected_identity':current['identity']}
                assert (await mcp.call_tool('request_provider_credential_delete',{'request':delete})).structured_content['status']=='pending'
                with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-provider-changes/requests/{delete_id}/accept',data=b''),timeout=10):pass
                result=await mcp.call_tool('execute_provider_credential_delete',{'request_id':delete_id})
                assert not result.is_error and result.structured_content['result']=='deleted' and SECRET not in str(result.content)
                assert (await mcp.call_tool('get_provider_credential_context',{'provider':'openai'})).structured_content['state']=='absent'
        asyncio.run(scenario())
        captured=capfd.readouterr()
        assert SECRET not in captured.out+captured.err
        assert SECRET.encode() not in (tmp_path/'newsrs.sqlite3').read_bytes()
        assert agent.get('/api/v1/provider-changes/policy/save',headers=auth(SAVE)).status_code==403
        assert agent.post('/api/v1/provider-changes/save',headers=auth(DELETE),json={'request_id':str(uuid4()),'provider':'openai','action':'save','expected_identity':'a'*64}).status_code==403
        duplicate=agent.post(f'/api/v1/provider-changes/{uuid4()}/save',headers={**auth(SAVE),'Content-Type':'application/json'},
                             content='{"key":"'+SECRET+'","key":"different"}')
        assert duplicate.status_code==400 and SECRET not in duplicate.text
        invalid=agent.post('/api/v1/provider-changes/save',headers=auth(SAVE),json={'request_id':str(uuid4()),'provider':'openai',
            'action':'save','expected_identity':'a'*64,'key':SECRET})
        assert invalid.status_code==400 and SECRET not in invalid.text
    finally:
        for process in processes:process.terminate()
        for process in processes:
            stdout,stderr=process.communicate(timeout=10)
            assert SECRET not in stdout+stderr and SAVE not in stdout+stderr and DELETE not in stdout+stderr
        local.close();agent.close();engine.dispose()
