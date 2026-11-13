import asyncio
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
from test_agent_obs_scene_create_prepare import configure, proposal
from test_obs_scene import SceneObs, fixture

READ = 'R' * 43
WRITE = 'W' * 43
BASE = '/api/v1/obs-scene-creation'
LOCAL = '/api/v1/agent-obs-scene-create'


def test_agent_scopes_approval_and_replay(tmp_path, monkeypatch):
    ui, scene = fixture(tmp_path, monkeypatch)
    with SceneObs() as obs:
        configure(monkeypatch, obs)
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_CREATE_READ_TOKEN', READ)
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_CREATE_WRITE_TOKEN', WRITE)
        api = client()
        data = proposal(scene).model_dump()
        capability = api.get(BASE+'/capabilities', headers=auth(READ))
        assert capability.status_code == 200 and capability.headers['cache-control'] == 'private, no-store'
        assert {key:capability.json()[key] for key in ('browser_source','vlc_source','ffmpeg_source')} == {'browser_source':True,'vlc_source':False,'ffmpeg_source':False}
        assert api.get(BASE+'/capabilities', headers=auth(WRITE)).status_code == 403
        assert api.get(BASE+'/policy', headers=auth(READ)).json() == {'revision':0,'mode':'review'}
        assert api.post(BASE+'/requests', headers=auth(READ), json=data).status_code == 403
        pending = api.post(BASE+'/requests', headers=auth(WRITE), json=data)
        assert pending.status_code == 200 and pending.json()['status'] == 'pending'
        assert api.post(BASE+'/requests', headers=auth(WRITE), json=data).json() == pending.json()
        assert api.post(BASE+'/requests', headers=auth(WRITE), json={**data, 'show_current':True}).status_code == 409
        assert any(item['kind']=='agent-obs-scene-create-title' and item['count']==1 for item in ui.get('/api/v1/agent-review-summary').json()['counts'])
        assert 'test-password' not in pending.text
        assert api.get(BASE+'/requests/'+data['request_id'], headers=auth(WRITE)).status_code == 403
        assert api.post(BASE+'/requests/'+data['request_id']+'/execute', headers=auth(WRITE)).status_code == 409
        assert ui.post(LOCAL+'/requests/'+data['request_id']+'/accept').json()['status'] == 'approved'
        result = api.post(BASE+'/requests/'+data['request_id']+'/execute', headers=auth(WRITE)).json()
        assert result['status'] == 'completed' and result['result'] == 'created'
        assert not any(item['kind']=='agent-obs-scene-create-title' for item in ui.get('/api/v1/agent-review-summary').json()['counts'])
        assert api.post(BASE+'/requests/'+data['request_id']+'/execute', headers=auth(WRITE)).json() == result
        assert api.get(BASE+'/requests/'+data['request_id'], headers=auth(READ)).json() == result
        assert obs.requests.count('CreateScene') == 1
        api.close()


def test_actual_mcp_lost_response_can_be_recovered(tmp_path, monkeypatch):
    backend = Path(__file__).resolve().parents[1]
    ui, scene = fixture(tmp_path, monkeypatch)
    with SceneObs() as obs:
        configure(monkeypatch, obs)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        flag = tmp_path/'committed'
        script = '''import os,sys,time
from pathlib import Path
from newsrs import agent_obs_scene_create_review
original=agent_obs_scene_create_review.finish
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():flag.write_text('done');time.sleep(2)
 return result
agent_obs_scene_create_review.finish=delayed
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
        env = os.environ.copy()
        env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_OBS_SCENE_CREATE_READ_TOKEN=READ,
                   NEWSRS_AGENT_OBS_SCENE_CREATE_WRITE_TOKEN=WRITE,NEWSRS_AGENT_OBS_SCENE_PORT=str(obs.port),
                   NEWSRS_AGENT_OBS_SCENE_PASSWORD='test-password',NEWSRS_AGENT_OBS_SCENE_PAGE_PORT='5173',
                   NEWSRS_TEST_COMMITTED=str(flag))
        process = subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None: raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}{BASE}/policy',headers=auth(READ)),timeout=2): pass
                    break
                except URLError: time.sleep(.05)
            else: raise AssertionError('Agent service did not start')
            params = StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
                env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),
                     'NEWSRS_AGENT_OBS_SCENE_CREATE_READ_TOKEN':READ,'NEWSRS_AGENT_OBS_SCENE_CREATE_WRITE_TOKEN':WRITE,
                     'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_SCENE_CREATE_READ,OBS_SCENE_CREATE_WRITE'})
            async def exercise():
                async with Client(params) as mcp:
                    tools={item.name:item for item in (await mcp.list_tools()).tools}
                    assert tools['execute_obs_scene_create'].annotations.destructive_hint
                    assert 'execute_obs_scene_switch' not in tools
                    capabilities=await mcp.call_tool('get_obs_scene_create_capabilities',{})
                    assert not capabilities.is_error and capabilities.structured_content['browser_source'] is True
                    assert capabilities.structured_content['vlc_source'] is False
                    obs.browser=False;obs.ffmpeg=True
                    unsupported=await mcp.call_tool('get_obs_scene_create_capabilities',{})
                    assert not unsupported.is_error and unsupported.structured_content['browser_source'] is False
                    assert unsupported.structured_content['ffmpeg_source'] is True and not obs.scenes and not obs.inputs
                    obs.browser=True;obs.ffmpeg=False
                    data=proposal(scene).model_dump()
                    result=await mcp.call_tool('request_obs_scene_create',{'request':data})
                    assert not result.is_error and result.structured_content['status']=='pending'
                    assert (await mcp.call_tool('execute_obs_scene_create',{'request_id':data['request_id']})).is_error
                    assert ui.post(LOCAL+'/requests/'+data['request_id']+'/accept').json()['status']=='approved'
                    task=asyncio.create_task(mcp.call_tool('execute_obs_scene_create',{'request_id':data['request_id']}))
                    for _ in range(100):
                        if flag.exists(): break
                        await asyncio.sleep(.05)
                    else: raise AssertionError('Result not committed')
                    task.cancel()
                    try: await task
                    except asyncio.CancelledError: pass
                    found=await mcp.call_tool('get_obs_scene_create_request',{'request_id':data['request_id']})
                    assert not found.is_error and found.structured_content['result']=='created'
                    replay=await mcp.call_tool('execute_obs_scene_create',{'request_id':data['request_id']})
                    assert not replay.is_error and replay.structured_content==found.structured_content
                    assert obs.requests.count('CreateScene')==1
            asyncio.run(exercise())
        finally:
            process.terminate()
            out,err=process.communicate(timeout=10)
        assert READ not in out+err and WRITE not in out+err and 'test-password' not in out+err
