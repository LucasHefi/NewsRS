from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from newsrs import agent_stream_control as service
from newsrs.backup_bundle import create_backup,restore_backup
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue
from test_obs_stream_control import FakeStreamObs

PREVIEW='f'*43
START='F'*43
STOP='K'*43
BASE='/api/v1/obs-stream'
USER='/api/v1/agent-stream-control'

@pytest.fixture(autouse=True)
def clear():
    with service._guard:service._pending.clear()
    yield
    with service._guard:service._pending.clear()

def setup(tmp_path,monkeypatch,obs):
    _,engine,_,_,ordinary,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_CONTROL_PORT',str(obs.port))
    monkeypatch.setenv('NEWSRS_AGENT_OBS_CONTROL_PASSWORD','test-password')
    monkeypatch.setenv('NEWSRS_AGENT_OBS_STREAM_PREVIEW_TOKEN',PREVIEW)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_STREAM_START_TOKEN',START)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_STREAM_STOP_TOKEN',STOP)
    return engine,ordinary,client()

def preview(api,action):
    result=api.post(BASE+'/preview',headers=auth(PREVIEW),json={'action':action})
    assert result.status_code==200,result.text
    assert all(secret not in result.text for secret in ('private-test-stream-key','private-test-account','test-password','synthetic.invalid'))
    return result.json()['ticket']

def test_start_and_stop_review_permissions_replay_and_backup(tmp_path,monkeypatch):
    with FakeStreamObs() as obs:
        engine,ordinary,api=setup(tmp_path,monkeypatch,obs)
        try:
            assert api.get(BASE+'/policy',headers=auth(PREVIEW)).json()=={'mode':'review','revision':0}
            ticket=preview(api,'start');data={'request_id':str(uuid4()),'ticket':ticket,'action':'start'}
            assert api.post(BASE+'/requests',headers=auth(STOP),json=data).status_code==403
            pending=api.post(BASE+'/requests',headers=auth(START),json=data)
            assert pending.status_code==200,pending.text
            assert pending.json()['status']=='pending' and ticket not in pending.text
            lookup=ordinary.get(USER+'/requests/'+data['request_id'])
            assert lookup.status_code==200 and lookup.json()==pending.json() and lookup.headers['cache-control']=='private, no-store'
            assert ordinary.get(USER+'/requests/'+str(uuid4())).status_code==404
            assert api.post(BASE+'/requests',headers=auth(START),json=data).json()==pending.json()
            assert api.post(BASE+'/execute',headers=auth(START),json=data).status_code==409
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').json()['status']=='approved'
            assert ordinary.get(USER+'/requests/'+data['request_id']).json()['status']=='approved'
            result=api.post(BASE+'/execute',headers=auth(START),json=data)
            assert result.status_code==200,result.text
            assert result.json()['status']=='completed' and result.json()['result']['outcome']=='observed'
            assert api.post(BASE+'/execute',headers=auth(START),json=data).json()==result.json()
            assert api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW)).json()==result.json()
            ticket=preview(api,'stop');stop={'request_id':str(uuid4()),'ticket':ticket,'action':'stop'}
            assert api.post(BASE+'/requests',headers=auth(START),json=stop).status_code==403
            assert api.post(BASE+'/requests',headers=auth(STOP),json=stop).json()['status']=='pending'
            assert ordinary.post(USER+'/requests/'+stop['request_id']+'/accept').status_code==200
            assert api.post(BASE+'/execute',headers=auth(STOP),json=stop).json()['result']['outcome']=='observed'
            assert obs.requests.count('StartStream')==1 and obs.requests.count('StopStream')==1
            archive=tmp_path/'stream.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored';restore_backup(archive,restored)
            monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
            assert api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW)).json()==result.json()
        finally:engine.dispose()

def test_direct_conflicts_destination_and_concurrency(tmp_path,monkeypatch):
    with FakeStreamObs() as obs:
        engine,ordinary,api=setup(tmp_path,monkeypatch,obs)
        try:
            assert ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':0}).status_code==200
            ticket=preview(api,'start');data={'request_id':str(uuid4()),'ticket':ticket,'action':'start'}
            assert api.post(BASE+'/requests',headers=auth(START),json=data).json()['status']=='approved'
            obs.service['streamServiceSettings']['key']='changed-secret'
            result=api.post(BASE+'/execute',headers=auth(START),json=data)
            assert result.json()['result']['outcome']=='conflict' and 'StartStream' not in obs.requests
            ticket=preview(api,'start');data={'request_id':str(uuid4()),'ticket':ticket,'action':'start'}
            assert api.post(BASE+'/requests',headers=auth(START),json=data).status_code==200
            with ThreadPoolExecutor(max_workers=2) as pool:r=list(pool.map(lambda _:api.post(BASE+'/execute',headers=auth(START),json=data),range(2)))
            assert all(x.status_code==200 for x in r) and {x.json()['status'] for x in r}<={'running','completed'}
            assert obs.requests.count('StartStream')==1
        finally:engine.dispose()

def test_revoked_grant_expired_or_changed_policy_prevents_start(tmp_path,monkeypatch):
    with FakeStreamObs() as obs:
        engine,ordinary,api=setup(tmp_path,monkeypatch,obs)
        try:
            ticket=preview(api,'start');data={'request_id':str(uuid4()),'ticket':ticket,'action':'start'}
            assert api.post(BASE+'/requests',headers=auth(START),json=data).status_code==200
            assert ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':1}).status_code==200
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==409
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/reject').status_code==200
            ticket=preview(api,'start');data={'request_id':str(uuid4()),'ticket':ticket,'action':'start'}
            assert api.post(BASE+'/requests',headers=auth(START),json=data).status_code==200
            monkeypatch.setenv('NEWSRS_AGENT_OBS_STREAM_PREVIEW_TOKEN','X'*43)
            assert api.post(BASE+'/execute',headers=auth(START),json=data).status_code==409
            assert 'StartStream' not in obs.requests
        finally:engine.dispose()

def test_uncertain_response_is_not_replayed(tmp_path,monkeypatch):
    with FakeStreamObs(disconnect=True) as obs:
        engine,ordinary,api=setup(tmp_path,monkeypatch,obs)
        try:
            ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':0})
            ticket=preview(api,'start');data={'request_id':str(uuid4()),'ticket':ticket,'action':'start'}
            assert api.post(BASE+'/requests',headers=auth(START),json=data).status_code==200
            result=api.post(BASE+'/execute',headers=auth(START),json=data)
            assert result.status_code==200 and result.json()['result']['outcome']=='uncertain'
            assert api.post(BASE+'/execute',headers=auth(START),json=data).json()==result.json()
            assert obs.requests.count('StartStream')==1
        finally:engine.dispose()

def test_restore_previous_schema(tmp_path,monkeypatch):
    with FakeStreamObs() as obs:
        engine,ordinary,_=setup(tmp_path,monkeypatch,obs);engine.dispose()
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
        db.execute('DROP TABLE agent_scene_control_requests')
        db.execute('DROP TABLE agent_scene_control_policy')
        db.execute('DROP TABLE agent_stream_control_requests');db.execute('DROP TABLE agent_stream_control_policy')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0060_agent_obs_video_review'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0060_agent_obs_video_review')
    restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get(USER+'/settings').json()=={'revision':0,'mode':'review'}

def test_real_stdio_mcp_stream_start_stop_on_simulated_obs(tmp_path,monkeypatch):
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
    with FakeStreamObs() as obs:
        engine,ordinary,_=setup(tmp_path,monkeypatch,obs)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
        process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs-stream/policy',headers=auth(PREVIEW)),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
                'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_STREAM_PREVIEW_TOKEN':PREVIEW,
                'NEWSRS_AGENT_OBS_STREAM_START_TOKEN':START,'NEWSRS_AGENT_OBS_STREAM_STOP_TOKEN':STOP,
                'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_STREAM_PREVIEW,OBS_STREAM_START,OBS_STREAM_STOP'})
            async def exercise():
                async with Client(params) as mcp:
                    assert (await mcp.call_tool('get_obs_stream_policy',{})).structured_content['mode']=='review'
                    for action in ('start','stop'):
                        state=await mcp.call_tool('preview_obs_stream',{'action':action})
                        assert not state.is_error and state.structured_content['snapshot']['active']==(action=='stop')
                        ticket=state.structured_content['ticket'];rid=str(uuid4());args={'request_id':rid,'ticket':ticket}
                        proposed=await mcp.call_tool('request_obs_stream_'+action,args)
                        assert not proposed.is_error and proposed.structured_content['status']=='pending'
                        assert all(secret not in str(proposed.content) for secret in (ticket,'private-test-stream-key','private-test-account','test-password'))
                        assert (await mcp.call_tool('execute_obs_stream_'+action,args)).is_error
                        assert ordinary.post(USER+'/requests/'+rid+'/accept').status_code==200
                        done=await mcp.call_tool('execute_obs_stream_'+action,args)
                        assert not done.is_error and done.structured_content['result']['outcome']=='observed'
                        assert (await mcp.call_tool('get_obs_stream_request',{'request_id':rid})).structured_content==done.structured_content
                        assert (await mcp.call_tool('execute_obs_stream_'+action,args)).structured_content==done.structured_content
                    assert obs.requests.count('StartStream')==1 and obs.requests.count('StopStream')==1
            asyncio.run(exercise())
        finally:
            process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
        assert all(x not in out+err for x in (PREVIEW,START,STOP,'test-password','private-test-stream-key','private-test-account'))

def test_tampered_preview_and_interrupted_request_never_execute(tmp_path,monkeypatch):
    from datetime import datetime,timedelta,timezone
    import json
    from newsrs.alert_history import timestamp
    with FakeStreamObs() as obs:
        engine,ordinary,api=setup(tmp_path,monkeypatch,obs)
        try:
            ticket=preview(api,'start');data={'request_id':str(uuid4()),'ticket':ticket,'action':'start'}
            assert api.post(BASE+'/requests',headers=auth(START),json=data).status_code==200
            with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
                current=db.execute('SELECT snapshot_json FROM agent_stream_control_requests WHERE id=?',(data['request_id'],)).fetchone()
                snapshot=json.loads(current[0]);snapshot['scene']='Fake scene'
                db.execute('UPDATE agent_stream_control_requests SET snapshot_json=? WHERE id=?',(json.dumps(snapshot),data['request_id']))
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
            assert api.post(BASE+'/execute',headers=auth(START),json=data).status_code==409
            assert 'StartStream' not in obs.requests
            ticket=preview(api,'start');data={'request_id':str(uuid4()),'ticket':ticket,'action':'start'}
            assert api.post(BASE+'/requests',headers=auth(START),json=data).status_code==200
            old=timestamp((datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat())
            with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
                db.execute("UPDATE agent_stream_control_requests SET status='running',started_at=? WHERE id=?",(old,data['request_id']))
            state=api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW))
            assert state.json()['status']=='uncertain'
            assert api.post(BASE+'/execute',headers=auth(START),json=data).json()==state.json()
            assert 'StartStream' not in obs.requests
        finally:engine.dispose()

def test_real_mcp_interrupted_reply_after_start_is_not_replayed(tmp_path,monkeypatch):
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
    with FakeStreamObs() as obs:
        engine,ordinary,_=setup(tmp_path,monkeypatch,obs)
        assert ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1];flag=tmp_path/'stream-written'
        script='''import asyncio,os
from pathlib import Path
from newsrs import agent_stream_control
original=agent_stream_control.execute
async def delayed(*args,**kwargs):
 result=await original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_STREAM_WRITTEN']).write_text('done')
 await asyncio.sleep(2)
 return result
agent_stream_control.execute=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
        env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_STREAM_WRITTEN=str(flag))
        process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs-stream/policy',headers=auth(PREVIEW)),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
                'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_STREAM_PREVIEW_TOKEN':PREVIEW,
                'NEWSRS_AGENT_OBS_STREAM_START_TOKEN':START,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_STREAM_PREVIEW,OBS_STREAM_START'})
            async def exercise():
                async with Client(params) as mcp:
                    state=await mcp.call_tool('preview_obs_stream',{'action':'start'});rid=str(uuid4())
                    args={'request_id':rid,'ticket':state.structured_content['ticket']}
                    assert (await mcp.call_tool('request_obs_stream_start',args)).structured_content['status']=='approved'
                    pending=asyncio.create_task(mcp.call_tool('execute_obs_stream_start',args))
                    for _ in range(100):
                        if flag.exists():break
                        await asyncio.sleep(.05)
                    else:raise AssertionError('Stream command did not occur')
                    pending.cancel()
                    try:await pending
                    except asyncio.CancelledError:pass
                    state=await mcp.call_tool('get_obs_stream_request',{'request_id':rid})
                    assert state.structured_content['status'] in ('running','completed','uncertain')
                    repeated=await mcp.call_tool('execute_obs_stream_start',args)
                    assert repeated.structured_content['status'] in ('running','completed','uncertain')
                    for _ in range(100):
                        state=await mcp.call_tool('get_obs_stream_request',{'request_id':rid})
                        if state.structured_content['status']!='running':break
                        await asyncio.sleep(.05)
                    assert state.structured_content['status'] in ('completed','uncertain')
                    assert obs.requests.count('StartStream')==1
            asyncio.run(exercise())
        finally:
            process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
        assert all(x not in out+err for x in (PREVIEW,START,'test-password','private-test-stream-key','private-test-account'))
