from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from newsrs import agent_scene_control as service
from newsrs.backup_bundle import create_backup,restore_backup
from test_agent_audio_api import auth,client
from test_obs_scene import fixture_playlist_scene
from test_obs_scene_control import SceneControlObs

PREVIEW='U'*43
SWITCH='V'*43
AUDIO='W'*43
VISUAL='Y'*43
BASE='/api/v1/obs-scene-control'
USER='/api/v1/agent-scene-control'

@pytest.fixture(autouse=True)
def clear():
    with service._guard:service._pending.clear()
    yield
    with service._guard:service._pending.clear()

def setup(tmp_path,monkeypatch,obs):
    ordinary,_,playlist=fixture_playlist_scene(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_PORT',str(obs.port))
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_PASSWORD','test-password')
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_PREVIEW_TOKEN',PREVIEW)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_SWITCH_TOKEN',SWITCH)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_AUDIO_TOKEN',AUDIO)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SCENE_VISUAL_TOKEN',VISUAL)
    return ordinary,client(),playlist

def intent(obs,action):return {'scene_name':obs.scene,'action':action,'audio_name':obs.audio,'audio_port':19321,'audio_kind':'hls'}
def preview(api,obs,action):
    response=api.post(BASE+'/preview',headers=auth(PREVIEW),json=intent(obs,action))
    assert response.status_code==200,response.text
    assert 'test-password' not in response.text and '127.0.0.1:19321' not in response.text and 'settings_hash' not in response.text
    return response.json()

def test_all_scene_actions_require_review_and_return_receipts(tmp_path,monkeypatch):
    with SceneControlObs() as obs:
        obs.visual_size=(640,480)
        ordinary,api,_=setup(tmp_path,monkeypatch,obs)
        assert api.get(BASE+'/policy',headers=auth(PREVIEW)).json()=={'mode':'review','revision':0}
        tokens={'scene':SWITCH,'audio_on':AUDIO,'audio_off':AUDIO,'resize_visual':VISUAL,'fit_visual':VISUAL}
        for action in tokens:
            state=preview(api,obs,action);assert state['outcome']=='preview',state
            data={'request_id':str(uuid4()),'ticket':state['ticket'],'action':action};token=tokens[action]
            assert api.post(BASE+'/requests',headers=auth(PREVIEW),json=data).status_code==403
            pending=api.post(BASE+'/requests',headers=auth(token),json=data)
            assert pending.status_code==200,pending.text
            assert pending.json()['status']=='pending' and data['ticket'] not in pending.text
            lookup=ordinary.get(USER+'/requests/'+data['request_id'])
            assert lookup.status_code==200 and lookup.json()==pending.json() and lookup.headers['cache-control']=='private, no-store'
            assert ordinary.get(USER+'/requests/'+str(uuid4())).status_code==404
            assert api.post(BASE+'/requests',headers=auth(token),json=data).json()==pending.json()
            assert api.post(BASE+'/execute',headers=auth(token),json=data).status_code==409
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
            assert ordinary.get(USER+'/requests/'+data['request_id']).json()['status']=='approved'
            result=api.post(BASE+'/execute',headers=auth(token),json=data)
            assert result.status_code==200,result.text
            assert result.json()['status']=='completed' and result.json()['result']=='changed'
            assert api.post(BASE+'/execute',headers=auth(token),json=data).json()==result.json()
            assert api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW)).json()==result.json()
        assert obs.current==obs.scene and not obs.enabled and obs.visual_size==obs.canvas
        assert obs.requests.count('SetCurrentProgramScene')==1 and obs.requests.count('SetSceneItemEnabled')==2
        assert obs.requests.count('SetInputSettings')==1 and obs.requests.count('SetSceneItemTransform')==1
        archive=tmp_path/'scene.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored));assert api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW)).json()==result.json()

def test_playlist_change_policy_and_scopes_stop_stale_actions(tmp_path,monkeypatch):
    with SceneControlObs() as obs:
        ordinary,api,playlist=setup(tmp_path,monkeypatch,obs)
        state=preview(api,obs,'audio_on');data={'request_id':str(uuid4()),'ticket':state['ticket'],'action':'audio_on'}
        assert api.post(BASE+'/requests',headers=auth(SWITCH),json=data).status_code==403
        assert api.post(BASE+'/requests',headers=auth(AUDIO),json=data).status_code==200
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
        assert ordinary.put('/api/v1/playlist/order',json={'entry_ids':[x['id'] for x in reversed(playlist['entries'])],'expected_revision':playlist['revision']}).status_code==200
        result=api.post(BASE+'/execute',headers=auth(AUDIO),json=data)
        assert result.status_code==200 and result.json()['result']=='playlist_changed'
        assert 'SetSceneItemEnabled' not in obs.requests
        state=preview(api,obs,'scene');data={'request_id':str(uuid4()),'ticket':state['ticket'],'action':'scene'}
        assert api.post(BASE+'/requests',headers=auth(SWITCH),json=data).status_code==200
        assert ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':1}).status_code==200
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==409
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/reject').status_code==200

def test_concurrent_direct_and_uncertain_does_not_replay(tmp_path,monkeypatch):
    with SceneControlObs(drop=True) as obs:
        ordinary,api,_=setup(tmp_path,monkeypatch,obs)
        assert ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        state=preview(api,obs,'scene');data={'request_id':str(uuid4()),'ticket':state['ticket'],'action':'scene'}
        assert api.post(BASE+'/requests',headers=auth(SWITCH),json=data).json()['status']=='approved'
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:api.post(BASE+'/execute',headers=auth(SWITCH),json=data),range(2)))
        assert all(r.status_code==200 for r in results) and {r.json()['status'] for r in results}<={'running','completed'}
        saved=api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW)).json()
        assert saved['result']=='uncertain' and obs.requests.count('SetCurrentProgramScene')==1
        assert api.post(BASE+'/execute',headers=auth(SWITCH),json=data).json()==saved

def test_previous_schema_restores_default(tmp_path,monkeypatch):
    with SceneControlObs() as obs:ordinary,_,_=setup(tmp_path,monkeypatch,obs)
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('DROP TABLE agent_vst3_recovery_requests');db.execute('DROP TABLE agent_vst3_recovery_policy');db.execute('DROP TABLE agent_vst3_render_requests');db.execute('DROP TABLE agent_vst3_render_policy');db.execute('DROP TABLE agent_vst3_scan_requests');db.execute('DROP TABLE agent_vst3_scan_policy');db.execute('DROP TABLE agent_vst3_setting_requests');db.execute('DROP TABLE agent_visual_delete_requests');db.execute('DROP TABLE agent_visual_delete_policy');db.execute('DROP TABLE agent_visual_imports');db.execute('DROP TABLE agent_music_start_requests');db.execute('DROP TABLE agent_music_start_policy');db.execute('DROP TABLE agent_model_verify_requests');db.execute('DROP TABLE agent_model_selection_requests');db.execute('DROP TABLE agent_model_selection_policy');db.execute('DROP TABLE agent_hls_control_requests');db.execute('DROP TABLE agent_hls_control_policy');db.execute('DROP TABLE agent_local_start_requests')
        db.execute('DROP TABLE idle_player_presence')
        db.execute('DROP TABLE idle_player_epoch')
        db.execute('DROP TABLE agent_local_control_requests')
        db.execute('DROP TABLE agent_local_control_policy')
        db.execute('DROP TABLE local_player_report')
        db.execute('DROP TABLE agent_feed_conflict_requests')
        db.execute('DROP TABLE agent_feed_conflict_policy')
        db.execute('DROP TABLE agent_opml_requests')
        db.execute('DROP TABLE agent_opml_policy')
        db.execute('DROP TABLE agent_feed_delete_requests')
        db.execute('DROP TABLE agent_feed_delete_policy')
        db.execute('DROP TABLE agent_feed_refresh_requests')
        db.execute('DROP TABLE agent_feed_refresh_policy')
        db.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_memory_percent')
        db.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_percent')
        db.execute('DROP TABLE agent_prompt_imports')
        db.execute('DROP TABLE agent_feed_rule_requests')
        db.execute('DROP TABLE agent_feed_rule_policy')
        db.execute('DROP TABLE agent_feed_update_requests')
        db.execute('DROP TABLE agent_feed_update_policy')
        db.execute('DROP TRIGGER feed_configuration_version_changed')
        db.execute('DROP TABLE feed_configuration_versions')
        db.execute('DROP TABLE agent_feed_creations')
        db.execute('DROP TABLE agent_alert_settings_requests')
        db.execute('DROP TABLE agent_obs_sync_requests')
        db.execute('DROP TABLE agent_obs_sync_policy')
        db.execute('DROP TABLE agent_scene_control_requests');db.execute('DROP TABLE agent_scene_control_policy')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0061_agent_stream_control'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0061_agent_stream_control')
    restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get(USER+'/settings').json()=={'revision':0,'mode':'review'}

def test_real_stdio_mcp_all_scene_actions(tmp_path,monkeypatch):
    import asyncio
    import os
    from pathlib import Path
    import socket
    import subprocess
    import sys
    import time
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    with SceneControlObs() as obs:
        obs.visual_size=(640,480);ordinary,_,_=setup(tmp_path,monkeypatch,obs)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
        process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs-scene-control/policy',headers=auth(PREVIEW)),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
                'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_SCENE_PREVIEW_TOKEN':PREVIEW,
                'NEWSRS_AGENT_OBS_SCENE_SWITCH_TOKEN':SWITCH,'NEWSRS_AGENT_OBS_SCENE_AUDIO_TOKEN':AUDIO,
                'NEWSRS_AGENT_OBS_SCENE_VISUAL_TOKEN':VISUAL,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_SCENE_PREVIEW,OBS_SCENE_SWITCH,OBS_SCENE_AUDIO,OBS_SCENE_VISUAL'})
            async def exercise():
                async with Client(params) as mcp:
                    assert (await mcp.call_tool('get_obs_scene_policy',{})).structured_content['mode']=='review'
                    for action,kind in [('scene','switch'),('audio_on','audio'),('audio_off','audio'),('resize_visual','visual'),('fit_visual','visual')]:
                        p=await mcp.call_tool('preview_obs_scene',{'intent':intent(obs,action)})
                        assert not p.is_error and p.structured_content['outcome']=='preview',str(p.content)
                        rid=str(uuid4());args={'request_id':rid,'ticket':p.structured_content['ticket']}
                        if kind!='switch':args['action']=action
                        proposed=await mcp.call_tool('request_obs_scene_'+kind,args)
                        assert not proposed.is_error and proposed.structured_content['status']=='pending'
                        assert (await mcp.call_tool('execute_obs_scene_'+kind,args)).is_error
                        assert ordinary.post(USER+'/requests/'+rid+'/accept').status_code==200
                        done=await mcp.call_tool('execute_obs_scene_'+kind,args)
                        assert not done.is_error and done.structured_content['result']=='changed',str(done.content)
                        assert (await mcp.call_tool('get_obs_scene_request',{'request_id':rid})).structured_content==done.structured_content
                        assert (await mcp.call_tool('execute_obs_scene_'+kind,args)).structured_content==done.structured_content
                    assert obs.requests.count('SetCurrentProgramScene')==1 and obs.requests.count('SetSceneItemEnabled')==2
                    assert obs.requests.count('SetInputSettings')==1 and obs.requests.count('SetSceneItemTransform')==1
            asyncio.run(exercise())
        finally:
            process.terminate();out,err=process.communicate(timeout=10)
        assert all(x not in out+err for x in (PREVIEW,SWITCH,AUDIO,VISUAL,'test-password'))

def test_tamper_or_abandoned_execution_never_replays(tmp_path,monkeypatch):
    from datetime import datetime,timedelta,timezone
    import json
    from newsrs.alert_history import timestamp
    with SceneControlObs() as obs:
        ordinary,api,_=setup(tmp_path,monkeypatch,obs)
        state=preview(api,obs,'scene');data={'request_id':str(uuid4()),'ticket':state['ticket'],'action':'scene'}
        assert api.post(BASE+'/requests',headers=auth(SWITCH),json=data).status_code==200
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            row=db.execute('SELECT snapshot_json FROM agent_scene_control_requests WHERE id=?',(data['request_id'],)).fetchone()
            snapshot=json.loads(row[0]);snapshot['current_scene']='Podvržená scéna'
            db.execute('UPDATE agent_scene_control_requests SET snapshot_json=? WHERE id=?',(json.dumps(snapshot),data['request_id']))
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
        assert api.post(BASE+'/execute',headers=auth(SWITCH),json=data).status_code==409
        assert 'SetCurrentProgramScene' not in obs.requests
        state=preview(api,obs,'scene');data={'request_id':str(uuid4()),'ticket':state['ticket'],'action':'scene'}
        assert api.post(BASE+'/requests',headers=auth(SWITCH),json=data).status_code==200
        old=timestamp((datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat())
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute("UPDATE agent_scene_control_requests SET status='running',started_at=? WHERE id=?",(old,data['request_id']))
        state=api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW))
        assert state.json()['status']=='uncertain' and api.post(BASE+'/execute',headers=auth(SWITCH),json=data).json()==state.json()
        assert 'SetCurrentProgramScene' not in obs.requests

def test_real_mcp_interrupted_response_after_scene_change(tmp_path,monkeypatch):
    import asyncio
    import os
    from pathlib import Path
    import socket
    import subprocess
    import sys
    import time
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    with SceneControlObs() as obs:
        ordinary,_,_=setup(tmp_path,monkeypatch,obs)
        assert ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1];flag=tmp_path/'scene-written'
        bootstrap='''import asyncio,os
from pathlib import Path
from newsrs import agent_scene_control
original=agent_scene_control.execute
async def delayed(*args,**kwargs):
 result=await original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_SCENE_WRITTEN']).write_text('done')
 await asyncio.sleep(2)
 return result
agent_scene_control.execute=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
        env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_SCENE_WRITTEN=str(flag))
        process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs-scene-control/policy',headers=auth(PREVIEW)),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
                'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_SCENE_PREVIEW_TOKEN':PREVIEW,
                'NEWSRS_AGENT_OBS_SCENE_SWITCH_TOKEN':SWITCH,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_SCENE_PREVIEW,OBS_SCENE_SWITCH'})
            async def exercise():
                async with Client(params) as mcp:
                    state=await mcp.call_tool('preview_obs_scene',{'intent':intent(obs,'scene')});rid=str(uuid4())
                    args={'request_id':rid,'ticket':state.structured_content['ticket']}
                    assert (await mcp.call_tool('request_obs_scene_switch',args)).structured_content['status']=='approved'
                    pending=asyncio.create_task(mcp.call_tool('execute_obs_scene_switch',args))
                    for _ in range(100):
                        if flag.exists():break
                        await asyncio.sleep(.05)
                    else:raise AssertionError('OBS change did not occur')
                    pending.cancel()
                    try:await pending
                    except asyncio.CancelledError:pass
                    state=await mcp.call_tool('get_obs_scene_request',{'request_id':rid})
                    assert state.structured_content['status'] in ('running','completed','uncertain')
                    repeated=await mcp.call_tool('execute_obs_scene_switch',args)
                    assert repeated.structured_content['status'] in ('running','completed','uncertain')
                    for _ in range(100):
                        state=await mcp.call_tool('get_obs_scene_request',{'request_id':rid})
                        if state.structured_content['status']!='running':break
                        await asyncio.sleep(.05)
                    assert state.structured_content['status'] in ('completed','uncertain')
                    assert obs.requests.count('SetCurrentProgramScene')==1
            asyncio.run(exercise())
        finally:
            process.terminate();out,err=process.communicate(timeout=10)
        assert all(x not in out+err for x in (PREVIEW,SWITCH,'test-password'))
