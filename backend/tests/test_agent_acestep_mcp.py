import asyncio,os,socket,subprocess,sys,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
from mcp import Client
from fastapi.testclient import TestClient
from newsrs.main import app as local_app
from mcp.client.stdio import StdioServerParameters
from newsrs import acestep_settings
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='a'*43
WRITE='b'*43

def test_real_mcp_approved_removal_in_local_ui_process(tmp_path,monkeypatch):
    _,engine,_,_,ordinary,*_=fixture_queue(tmp_path,monkeypatch)
    ordinary=TestClient(local_app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
    monkeypatch.setenv('NEWSRS_AGENT_ACESTEP_SETTINGS_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_ACESTEP_SETTINGS_WRITE_TOKEN',WRITE)
    monkeypatch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
    old_path=str(tmp_path/'previous-runtime');_,token=acestep_settings.save(old_path,None)
    denied={'request_id':str(uuid4()),'root':None,'expected_token':token,'expected_policy_revision':0}
    assert client().post('/api/v1/models/acestep/requests',headers=auth(READ),json=denied).status_code==403
    assert client().get('/api/v1/models/acestep/policy',headers=auth(WRITE)).status_code==403
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    processes=[subprocess.Popen([sys.executable,'-m','uvicorn',app,'--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for app,port in [('newsrs.main:app',ui_port),('newsrs.agent_audio_api:app',agent_port)]]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/models/acestep/policy',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_ACESTEP_SETTINGS_READ_TOKEN':READ,'NEWSRS_AGENT_ACESTEP_SETTINGS_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'ACESTEP_SETTINGS_READ,ACESTEP_SETTINGS_WRITE'})
        async def scenario():
            async with Client(options) as mcp:
                assert (await mcp.call_tool('get_acestep_settings_policy',{})).structured_content=={'revision':0,'mode':'review'}
                payload={'request_id':str(uuid4()),'root':None,'expected_token':token,'expected_policy_revision':0}
                requested=await mcp.call_tool('request_acestep_settings',{'request':payload});assert not requested.is_error,requested
                assert requested.structured_content['status']=='pending'
                assert (await mcp.call_tool('execute_acestep_settings',{'request_id':payload['request_id']})).is_error
                assert acestep_settings.read()==(old_path,token)
                approved=ordinary.post('/api/v1/agent-acestep-settings/requests/'+payload['request_id']+'/accept');assert approved.status_code==200,approved.text
                assert approved.json()['status']=='approved' and acestep_settings.read()==(old_path,token)
                done=await mcp.call_tool('execute_acestep_settings',{'request_id':payload['request_id']});assert not done.is_error,done
                assert done.structured_content['status']=='completed' and acestep_settings.read()==(None,done.structured_content['result_token'])
                assert (await mcp.call_tool('execute_acestep_settings',{'request_id':payload['request_id']})).structured_content==done.structured_content
                assert (await mcp.call_tool('get_acestep_settings_request',{'request_id':payload['request_id']})).structured_content==done.structured_content
        asyncio.run(scenario())
    finally:
        for p in processes:p.terminate()
        for p in processes:p.wait(timeout=10)
        ordinary.close();engine.dispose()
