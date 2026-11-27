from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from newsrs import agent_obs_sync as service
from newsrs.backup_bundle import create_backup,restore_backup
from test_agent_audio_api import auth,client
from test_obs_scene import fixture_playlist_scene
from test_obs_playlist_sync import SyncObs

PREVIEW='J'*43
WRITE='N'*43
BASE='/api/v1/obs-sync'
USER='/api/v1/agent-obs-sync'

@pytest.fixture(autouse=True)
def clear():
    with service._guard:service._pending.clear()
    yield
    with service._guard:service._pending.clear()

def setup(tmp_path,monkeypatch):
    ordinary,_,playlist=fixture_playlist_scene(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PREVIEW_TOKEN',PREVIEW)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_WRITE_TOKEN',WRITE)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PASSWORD','test-password')
    return ordinary,client(),playlist

def preview(api,obs):
    result=api.post(BASE+'/preview',headers=auth(PREVIEW),json={'input_name':obs.name,'audio_port':19321})
    assert result.status_code==200,result.text
    assert all(secret not in result.text for secret in ('test-password','settings_hash','127.0.0.1:19321'))
    return result.json()

def test_review_sync_replay_and_backup(tmp_path,monkeypatch):
    ordinary,api,playlist=setup(tmp_path,monkeypatch)
    with SyncObs(playlist) as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PORT',str(obs.port))
        ids=[item['id'] for item in reversed(playlist['entries'])]
        assert ordinary.put('/api/v1/playlist/order',json={'entry_ids':ids,'expected_revision':playlist['revision']}).status_code==200
        state=preview(api,obs);assert state['outcome']=='ready' and state['snapshot']['new_count']==2
        data={'request_id':str(uuid4()),'ticket':state['ticket']}
        assert api.get(BASE+'/policy',headers=auth(PREVIEW)).json()=={'mode':'review','revision':0}
        assert api.post(BASE+'/requests',headers=auth(PREVIEW),json=data).status_code==403
        pending=api.post(BASE+'/requests',headers=auth(WRITE),json=data)
        assert pending.status_code==200,pending.text
        assert pending.json()['status']=='pending' and data['ticket'] not in pending.text
        local=ordinary.get(USER+'/requests/'+data['request_id'])
        assert local.status_code==200 and local.json()==pending.json() and local.headers['cache-control']=='private, no-store'
        assert ordinary.get(USER+'/requests/'+str(uuid4())).status_code==404
        assert ordinary.get(USER+'/requests/invalid').status_code==422
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).json()==pending.json()
        assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).status_code==409 and not obs.writes
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
        assert ordinary.get(USER+'/requests/'+data['request_id']).json()['status']=='approved'
        result=api.post(BASE+'/execute',headers=auth(WRITE),json=data)
        assert result.status_code==200 and result.json()['result']=='applied',result.text
        assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).json()==result.json()
        assert [x['value'].split('/')[-2] for x in obs.settings['playlist']]==ids and len(obs.writes)==1
        archive=tmp_path/'sync.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored));assert api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW)).json()==result.json()

def test_stale_playlist_source_policy_and_concurrent_retries(tmp_path,monkeypatch):
    ordinary,api,playlist=setup(tmp_path,monkeypatch)
    with SyncObs(playlist) as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PORT',str(obs.port))
        state=preview(api,obs);data={'request_id':str(uuid4()),'ticket':state['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).status_code==200
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
        assert ordinary.put('/api/v1/playlist/order',json={'entry_ids':[x['id'] for x in reversed(playlist['entries'])],'expected_revision':playlist['revision']}).status_code==200
        assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).json()['result']=='changed' and not obs.writes
        state=preview(api,obs);data={'request_id':str(uuid4()),'ticket':state['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).status_code==200
        assert ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':1}).status_code==200
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==409
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/reject').status_code==200
        state=preview(api,obs);data={'request_id':str(uuid4()),'ticket':state['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).json()['status']=='approved'
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:api.post(BASE+'/execute',headers=auth(WRITE),json=data),range(2)))
        assert all(r.status_code==200 for r in results) and {r.json()['status'] for r in results}<={'running','completed'}
        assert len(obs.writes)==1

def test_active_or_changed_source_and_lost_write_response(tmp_path,monkeypatch):
    ordinary,api,playlist=setup(tmp_path,monkeypatch)
    with SyncObs(playlist) as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PORT',str(obs.port))
        obs.active=True;assert preview(api,obs)['outcome']=='active';obs.active=False
        ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':0})
        state=preview(api,obs);data={'request_id':str(uuid4()),'ticket':state['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).status_code==200
        obs.settings['loop']=True
        assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).json()['result']=='changed' and not obs.writes
        obs.settings['loop']=False;state=preview(api,obs);data={'request_id':str(uuid4()),'ticket':state['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).status_code==200
        obs.drop_write=True;result=api.post(BASE+'/execute',headers=auth(WRITE),json=data)
        assert result.json()['result']=='unknown' and len(obs.writes)==1
        assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).json()==result.json()

def test_previous_schema_restores_default(tmp_path,monkeypatch):
    ordinary,_,_=setup(tmp_path,monkeypatch)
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
        db.execute('DROP TABLE agent_obs_sync_requests');db.execute('DROP TABLE agent_obs_sync_policy')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0062_agent_scene_control'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0062_agent_scene_control')
    restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get(USER+'/settings').json()=={'revision':0,'mode':'review'}

def test_real_stdio_mcp_sync_and_interrupted_reply(tmp_path,monkeypatch):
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
    ordinary,_,playlist=setup(tmp_path,monkeypatch)
    with SyncObs(playlist) as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PORT',str(obs.port))
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1];flag=tmp_path/'sync-written'
        bootstrap='''import asyncio,os
from pathlib import Path
from newsrs import agent_obs_sync
original=agent_obs_sync.execute
async def delayed(*args,**kwargs):
 result=await original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_SYNC_WRITTEN']).write_text('done')
 await asyncio.sleep(2)
 return result
agent_obs_sync.execute=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
        env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_SYNC_WRITTEN=str(flag))
        process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if process.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs-sync/policy',headers=auth(PREVIEW)),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
                'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_SYNC_PREVIEW_TOKEN':PREVIEW,
                'NEWSRS_AGENT_OBS_SYNC_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_SYNC_PREVIEW,OBS_SYNC_WRITE'})
            async def exercise():
                async with Client(params) as mcp:
                    assert (await mcp.call_tool('get_obs_sync_policy',{})).structured_content['mode']=='review'
                    p=await mcp.call_tool('preview_obs_playlist_sync',{'intent':{'input_name':obs.name,'audio_port':19321}})
                    assert not p.is_error and p.structured_content['outcome']=='ready',str(p.content)
                    rid=str(uuid4());args={'request_id':rid,'ticket':p.structured_content['ticket']}
                    proposed=await mcp.call_tool('request_obs_playlist_sync',args)
                    assert not proposed.is_error and proposed.structured_content['status']=='pending'
                    assert args['ticket'] not in str(proposed.content) and 'settings_hash' not in str(proposed.content)
                    assert (await mcp.call_tool('execute_obs_playlist_sync',args)).is_error
                    assert ordinary.post(USER+'/requests/'+rid+'/accept').status_code==200
                    pending=asyncio.create_task(mcp.call_tool('execute_obs_playlist_sync',args))
                    for _ in range(100):
                        if flag.exists():break
                        await asyncio.sleep(.05)
                    else:raise AssertionError('OBS sync did not occur')
                    pending.cancel()
                    try:await pending
                    except asyncio.CancelledError:pass
                    result=await mcp.call_tool('get_obs_sync_request',{'request_id':rid})
                    assert result.structured_content['status'] in ('running','completed','uncertain')
                    repeated=await mcp.call_tool('execute_obs_playlist_sync',args)
                    assert repeated.structured_content['status'] in ('running','completed','uncertain')
                    for _ in range(100):
                        result=await mcp.call_tool('get_obs_sync_request',{'request_id':rid})
                        if result.structured_content['status']!='running':break
                        await asyncio.sleep(.05)
                    assert result.structured_content['status'] in ('completed','uncertain') and len(obs.writes)==1
            asyncio.run(exercise())
        finally:
            process.terminate();out,err=process.communicate(timeout=10)
        assert all(x not in out+err for x in (PREVIEW,WRITE,'test-password'))

def test_tampered_request_and_abandoned_execution_do_not_write(tmp_path,monkeypatch):
    from datetime import datetime,timedelta,timezone
    import json
    from newsrs.alert_history import timestamp
    ordinary,api,playlist=setup(tmp_path,monkeypatch)
    with SyncObs(playlist) as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PORT',str(obs.port))
        p=preview(api,obs);data={'request_id':str(uuid4()),'ticket':p['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).status_code==200
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            row=db.execute('SELECT snapshot_json FROM agent_obs_sync_requests WHERE id=?',(data['request_id'],)).fetchone()
            snap=json.loads(row[0]);snap['new_count']+=1
            db.execute('UPDATE agent_obs_sync_requests SET snapshot_json=? WHERE id=?',(json.dumps(snap),data['request_id']))
        assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
        assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).status_code==409 and not obs.writes
        p=preview(api,obs);data={'request_id':str(uuid4()),'ticket':p['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).status_code==200
        old=timestamp((datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat())
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute("UPDATE agent_obs_sync_requests SET status='running',started_at=? WHERE id=?",(old,data['request_id']))
        state=api.get(BASE+'/requests/'+data['request_id'],headers=auth(PREVIEW))
        assert state.json()['status']=='uncertain' and api.post(BASE+'/execute',headers=auth(WRITE),json=data).json()==state.json()
        assert not obs.writes

def test_playlist_changes_during_obs_recheck_stop_write(tmp_path,monkeypatch):
    ordinary,api,playlist=setup(tmp_path,monkeypatch)
    with SyncObs(playlist) as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PORT',str(obs.port))
        assert ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        p=preview(api,obs);data={'request_id':str(uuid4()),'ticket':p['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).status_code==200
        def change():
            ids=[x['id'] for x in reversed(playlist['entries'])]
            assert ordinary.put('/api/v1/playlist/order',json={'entry_ids':ids,'expected_revision':playlist['revision']}).status_code==200
        obs.before_media_response=change
        result=api.post(BASE+'/execute',headers=auth(WRITE),json=data)
        assert result.status_code==200 and result.json()['result']=='changed' and not obs.writes

def test_revoked_preview_permission_invalidates_request(tmp_path,monkeypatch):
    ordinary,api,playlist=setup(tmp_path,monkeypatch)
    with SyncObs(playlist) as obs:
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PORT',str(obs.port))
        ordinary.put(USER+'/settings',json={'mode':'direct','expected_revision':0})
        p=preview(api,obs);data={'request_id':str(uuid4()),'ticket':p['ticket']}
        assert api.post(BASE+'/requests',headers=auth(WRITE),json=data).status_code==200
        monkeypatch.setenv('NEWSRS_AGENT_OBS_SYNC_PREVIEW_TOKEN','Q'*43)
        assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).status_code==409 and not obs.writes
