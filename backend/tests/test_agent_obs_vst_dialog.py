import sqlite3
from uuid import uuid4
import pytest
from test_agent_audio_api import auth
from test_agent_obs_vst_control import setup, READ, WRITE
from test_obs_vst import FakeVstObs, SOURCE_ID
from newsrs.backup_bundle import create_backup,restore_backup

DIALOG='D'*43


def dialog():
    return {'action':'open_dialog','request_id':str(uuid4()),'source_name':'Test audio','source_uuid':SOURCE_ID,
            'expected_stream_active':False,'expected_recording_active':False}


def test_independent_policy_scopes_review_and_replay(tmp_path,monkeypatch):
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN',DIALOG)
        item=dialog();base='/api/v1/obs/vst/dialog-requests';url=base+'/'+item['request_id']+'/execute'
        assert api.post(base,headers=auth(WRITE),json=item).status_code==403
        assert api.post(base,headers=auth(READ),json=item).status_code==403
        assert api.get('/api/v1/obs/vst/dialog-policy',headers=auth(READ)).json()=={'revision':0,'mode':'review'}
        first=api.post(base,headers=auth(DIALOG),json=item);assert first.status_code==200 and first.json()['status']=='pending'
        assert first.json()['snapshot']['plugin'] is None
        assert api.post(base,headers=auth(DIALOG),json=item).json()==first.json()
        assert api.post(base,headers=auth(DIALOG),json={**item,'expected_stream_active':True}).status_code==409
        from test_agent_obs_vst_control import proposal
        other=proposal(api);other['request_id']=item['request_id']
        assert api.post('/api/v1/obs/vst/requests',headers=auth(WRITE),json=other).status_code==409
        assert api.post(url,headers=auth(DIALOG)).status_code==409
        assert api.post('/api/v1/obs/vst/requests/'+item['request_id']+'/execute',headers=auth(WRITE)).status_code==409
        assert 'OpenInputFiltersDialog' not in obs.requests
        assert ui.post('/api/v1/agent-obs-vst/requests/'+item['request_id']+'/accept').json()['status']=='approved'
        result=api.post(url,headers=auth(DIALOG)).json();assert result['status']=='completed' and result['result']=='requested'
        assert api.post(url,headers=auth(DIALOG)).json()==result
        assert obs.requests.count('OpenInputFiltersDialog')==1 and 'SetSourceFilterEnabled' not in obs.requests
        assert api.get('/api/v1/obs/vst/requests/'+item['request_id'],headers=auth(READ)).json()==result
        assert ui.put('/api/v1/agent-obs-vst/settings/dialog',json={'mode':'direct','expected_revision':1}).json()=={'revision':2,'mode':'direct'}
        assert ui.get('/api/v1/agent-obs-vst/settings').json()=={'revision':0,'mode':'review'}
        archive=tmp_path/'dialog.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert api.get('/api/v1/obs/vst/requests/'+item['request_id'],headers=auth(READ)).json()==result
        api.close();ui.close()


def test_changed_output_or_source_prevents_dialog(tmp_path,monkeypatch):
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN',DIALOG)
        base='/api/v1/obs/vst/dialog-requests'
        for change in ('stream','source','kind'):
            item=dialog();assert api.post(base,headers=auth(DIALOG),json=item).status_code==200
            assert ui.post('/api/v1/agent-obs-vst/requests/'+item['request_id']+'/accept').status_code==200
            if change=='stream':obs.stream=True
            elif change=='source':obs.source_id=str(uuid4())
            else:obs.inputs=[{'inputName':'Test audio','inputUuid':SOURCE_ID,'inputKind':'other_kind'}]
            result=api.post(base+'/'+item['request_id']+'/execute',headers=auth(DIALOG)).json()
            assert result['status']=='completed' and result['result']=='conflict'
            assert 'OpenInputFiltersDialog' not in obs.requests
            obs.stream=False;obs.source_id=SOURCE_ID;obs.inputs=None
        api.close();ui.close()


def test_uncertain_dialog_never_repeats(tmp_path,monkeypatch):
    with FakeVstObs(disconnect=True) as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN',DIALOG)
        item=dialog();base='/api/v1/obs/vst/dialog-requests'
        assert api.post(base,headers=auth(DIALOG),json=item).status_code==200
        assert ui.post('/api/v1/agent-obs-vst/requests/'+item['request_id']+'/accept').status_code==200
        url=base+'/'+item['request_id']+'/execute';result=api.post(url,headers=auth(DIALOG)).json()
        assert result['status']=='uncertain' and result['result'] is None
        assert api.post(url,headers=auth(DIALOG)).json()==result
        assert obs.requests.count('OpenInputFiltersDialog')==1
        api.close();ui.close()


def test_policy_change_invalidates_approval_without_changing_toggle_policy(tmp_path,monkeypatch):
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);monkeypatch.setenv('NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN',DIALOG)
        item=dialog();base='/api/v1/obs/vst/dialog-requests'
        assert api.post(base,headers=auth(DIALOG),json=item).status_code==200
        assert ui.post('/api/v1/agent-obs-vst/requests/'+item['request_id']+'/accept').status_code==200
        assert ui.put('/api/v1/agent-obs-vst/settings/dialog',json={'mode':'direct','expected_revision':1}).status_code==200
        assert api.post(base+'/'+item['request_id']+'/execute',headers=auth(DIALOG)).status_code==409
        assert api.post(base,headers=auth(DIALOG),json=dialog()).json()['status']=='approved'
        assert ui.get('/api/v1/agent-obs-vst/settings').json()=={'revision':0,'mode':'review'}
        assert 'OpenInputFiltersDialog' not in obs.requests
        api.close();ui.close()


def test_restore_0108_keeps_existing_toggle_receipts(tmp_path,monkeypatch):
    from test_agent_obs_vst_control import proposal
    with FakeVstObs() as obs:
        api,ui=setup(tmp_path,monkeypatch,obs);item=proposal(api)
        assert api.post('/api/v1/obs/vst/requests',headers=auth(WRITE),json=item).status_code==200
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy')
            db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0108_agent_obs_vst_control'")
        archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0108_agent_obs_vst_control');restore_backup(archive,tmp_path/'restored')
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
            assert db.execute('SELECT status FROM agent_obs_vst_requests').fetchone()==('expired',)
            assert db.execute('SELECT count(*) FROM agent_obs_vst_dialog_policy').fetchone()==(0,)
        api.close();ui.close()


def test_actual_mcp_lost_dialog_response(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    backend=Path(__file__).resolve().parents[1]
    with FakeVstObs() as obs:
        _,ui=setup(tmp_path,monkeypatch,obs)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        flag=tmp_path/'dialog-finished'
        script='''import os,sys,time
from pathlib import Path
from newsrs import agent_obs_vst_control
original=agent_obs_vst_control.finish
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 flag=Path(os.environ['NEWSRS_TEST_COMMITTED'])
 if not flag.exists():flag.write_text('done');time.sleep(2)
 return result
agent_obs_vst_control.finish=delayed
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
        env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_OBS_VST_READ_TOKEN=READ,NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN=DIALOG,
            NEWSRS_AGENT_OBS_VST_PORT=str(obs.port),NEWSRS_AGENT_OBS_VST_PASSWORD='test-password',NEWSRS_TEST_COMMITTED=str(flag))
        process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs/vst/sources',headers=auth(READ)),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
                env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_VST_READ_TOKEN':READ,'NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN':DIALOG,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_VST_READ,OBS_VST_DIALOG'})
            async def exercise():
                async with Client(params) as mcp:
                    tools={t.name:t for t in (await mcp.list_tools()).tools}
                    assert tools['execute_obs_vst_dialog'].annotations.destructive_hint
                    assert 'execute_obs_vst_toggle' not in tools
                    assert (await mcp.call_tool('get_obs_vst_dialog_policy',{})).structured_content=={'revision':0,'mode':'review'}
                    item=dialog();request=await mcp.call_tool('request_obs_vst_dialog',{'request':item})
                    assert not request.is_error and request.structured_content['status']=='pending'
                    assert (await mcp.call_tool('execute_obs_vst_dialog',{'request_id':item['request_id']})).is_error
                    assert ui.post('/api/v1/agent-obs-vst/requests/'+item['request_id']+'/accept').json()['status']=='approved'
                    pending=asyncio.create_task(mcp.call_tool('execute_obs_vst_dialog',{'request_id':item['request_id']}))
                    for _ in range(100):
                        if flag.exists():break
                        await asyncio.sleep(.05)
                    else:raise AssertionError('Dialog request not committed')
                    pending.cancel()
                    try:await pending
                    except asyncio.CancelledError:pass
                    found=await mcp.call_tool('get_obs_vst_request',{'request_id':item['request_id']})
                    assert not found.is_error and found.structured_content['status']=='completed' and found.structured_content['result']=='requested'
                    replay=await mcp.call_tool('execute_obs_vst_dialog',{'request_id':item['request_id']})
                    assert not replay.is_error and replay.structured_content==found.structured_content
                    assert obs.requests.count('OpenInputFiltersDialog')==1
            asyncio.run(exercise())
        finally:
            process.terminate();out,err=process.communicate(timeout=10);ui.close()
        assert READ not in out+err and DIALOG not in out+err and 'test-password' not in out+err
