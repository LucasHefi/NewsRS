from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='g'*43
THRESHOLDS='G'*43
MONITOR='H'*43
BASE='/api/v1/alert-thresholds/requests'
OBS='/api/v1/obs-alert-history/settings/requests'

def setup(tmp_path,monkeypatch):
    db,engine,_,_,ordinary,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_ALERTS_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_ALERTS_WRITE_TOKEN',THRESHOLDS)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_MONITOR_WRITE_TOKEN',MONITOR)
    return db,engine,ordinary,client()

def threshold(revision=0):
    return {'request_id':str(uuid4()),'revision':revision,'disk_warning_mib':2048,'disk_critical_mib':128,'gpu_warning_c':75,'gpu_critical_c':90}

def test_threshold_scopes_replay_conflict_and_backup(tmp_path,monkeypatch):
    _,engine,ordinary,api=setup(tmp_path,monkeypatch)
    try:
        data=threshold()
        assert api.get('/api/v1/alert-thresholds',headers=auth(READ)).json()['revision']==0
        assert api.post(BASE,headers=auth(READ),json=data).status_code==403
        assert api.post(BASE,headers=auth(MONITOR),json=data).status_code==403
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:api.post(BASE,headers=auth(THRESHOLDS),json=data),range(2)))
        assert all(r.status_code==200 for r in results) and results[0].json()==results[1].json()
        receipt=results[0].json();assert receipt['kind']=='thresholds' and receipt['result_revision']==1 and receipt['changed']
        assert ordinary.get('/api/v1/alert-thresholds').json()['disk_warning_mib']==2048
        assert api.post(BASE,headers=auth(THRESHOLDS),json={**data,'disk_warning_mib':4096}).status_code==409
        assert api.post(BASE,headers=auth(THRESHOLDS),json={**data,'request_id':str(uuid4())}).status_code==409
        assert api.post(BASE,headers=auth(THRESHOLDS),json={**data,'request_id':str(uuid4()),'revision':1,'disk_critical_mib':3000}).status_code==422
        assert api.get('/api/v1/alert-settings-requests/'+data['request_id'],headers=auth(READ)).json()==receipt
        archive=tmp_path/'settings.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored));assert api.post(BASE,headers=auth(THRESHOLDS),json=data).json()==receipt
    finally:engine.dispose()

def test_monitor_noop_version_and_competing_writers(tmp_path,monkeypatch):
    _,engine,ordinary,api=setup(tmp_path,monkeypatch)
    try:
        noop={'request_id':str(uuid4()),'enabled':False,'expected_revision':0}
        first=api.post(OBS,headers=auth(MONITOR),json=noop)
        assert first.status_code==200 and not first.json()['changed'] and first.json()['result_revision']==0
        create_backup(tmp_path,tmp_path/'noop.zip')
        data={'request_id':str(uuid4()),'enabled':True,'expected_revision':0}
        assert api.post(OBS,headers=auth(THRESHOLDS),json=data).status_code==403
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:api.post(OBS,headers=auth(MONITOR),json=data),range(2)))
        assert all(r.status_code==200 for r in results) and results[0].json()==results[1].json()
        assert results[0].json()['changed'] and ordinary.get('/api/v1/obs-alert-history').json()['enabled']
        assert api.post(OBS,headers=auth(MONITOR),json=noop).json()==first.json()
        assert api.post(OBS,headers=auth(MONITOR),json={**data,'request_id':str(uuid4())}).status_code==409
        assert ordinary.put('/api/v1/obs-alert-history/settings',json={'enabled':False,'expected_revision':1}).status_code==200
        assert api.post(OBS,headers=auth(MONITOR),json=data).json()==results[0].json()
        create_backup(tmp_path,tmp_path/'monitor.zip')
    finally:engine.dispose()

def test_atomic_failure_and_invalid_backup(tmp_path,monkeypatch):
    db,engine,ordinary,api=setup(tmp_path,monkeypatch)
    try:
        with sqlite3.connect(db) as c:c.execute("CREATE TRIGGER fail_receipt BEFORE INSERT ON agent_alert_settings_requests BEGIN SELECT RAISE(ABORT,'fail'); END")
        failure=TestClient(api.app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
        t=threshold();m={'request_id':str(uuid4()),'enabled':True,'expected_revision':0}
        assert failure.post(BASE,headers=auth(THRESHOLDS),json=t).status_code==500
        assert failure.post(OBS,headers=auth(MONITOR),json=m).status_code==500
        assert ordinary.get('/api/v1/alert-thresholds').json()['revision']==0
        assert ordinary.get('/api/v1/obs-alert-history').json()['revision']==0
        with sqlite3.connect(db) as c:c.execute('DROP TRIGGER fail_receipt')
        assert api.post(BASE,headers=auth(THRESHOLDS),json=t).status_code==200
        with sqlite3.connect(db) as c:c.execute("UPDATE agent_alert_settings_requests SET payload_json='{}' WHERE id=?",(t['request_id'],))
        with pytest.raises(BackupError,match='nastavení upozornění'):create_backup(tmp_path,tmp_path/'bad.zip')
    finally:engine.dispose()

def test_older_schema_restore(tmp_path,monkeypatch):
    db,engine,ordinary,_=setup(tmp_path,monkeypatch);engine.dispose()
    with sqlite3.connect(db) as c:
        c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy');c.execute('DROP TABLE agent_local_start_requests')
        c.execute('DROP TABLE idle_player_presence')
        c.execute('DROP TABLE idle_player_epoch')
        c.execute('DROP TABLE agent_local_control_requests')
        c.execute('DROP TABLE agent_local_control_policy')
        c.execute('DROP TABLE local_player_report')
        c.execute('DROP TABLE agent_feed_conflict_requests')
        c.execute('DROP TABLE agent_feed_conflict_policy')
        c.execute('DROP TABLE agent_opml_requests')
        c.execute('DROP TABLE agent_opml_policy')
        c.execute('DROP TABLE agent_feed_delete_requests')
        c.execute('DROP TABLE agent_feed_delete_policy')
        c.execute('DROP TABLE agent_feed_refresh_requests')
        c.execute('DROP TABLE agent_feed_refresh_policy')
        c.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_memory_percent')
        c.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_percent')
        c.execute('DROP TABLE agent_prompt_imports')
        c.execute('DROP TABLE agent_feed_rule_requests')
        c.execute('DROP TABLE agent_feed_rule_policy')
        c.execute('DROP TABLE agent_feed_update_requests')
        c.execute('DROP TABLE agent_feed_update_policy')
        c.execute('DROP TRIGGER feed_configuration_version_changed')
        c.execute('DROP TABLE feed_configuration_versions')
        c.execute('DROP TABLE agent_feed_creations')
        c.execute('DROP TABLE agent_alert_settings_requests')
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0063_agent_obs_sync'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0063_agent_obs_sync')
    restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get('/api/v1/alert-thresholds').json()['revision']==0

def test_real_stdio_mcp_settings_and_interrupted_response(tmp_path,monkeypatch):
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
    _,engine,ordinary,_=setup(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_alert_settings
original=agent_alert_settings.change_thresholds
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_alert_settings.change_thresholds=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/alert-thresholds',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_ALERTS_READ_TOKEN':READ,
            'NEWSRS_AGENT_ALERTS_WRITE_TOKEN':THRESHOLDS,'NEWSRS_AGENT_OBS_MONITOR_WRITE_TOKEN':MONITOR,
            'NEWSRS_MCP_ALLOWED_SCOPES':'ALERTS_READ,ALERTS_WRITE,OBS_MONITOR_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                assert (await mcp.call_tool('get_alert_thresholds',{})).structured_content['revision']==0
                data=threshold();pending=asyncio.create_task(mcp.call_tool('update_alert_thresholds',{'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Settings did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_alert_settings_request',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['result_revision']==1
                again=await mcp.call_tool('update_alert_thresholds',{'request':data})
                assert not again.is_error and again.structured_content==result.structured_content
                assert (await mcp.call_tool('get_alert_thresholds',{})).structured_content['revision']==1
                m={'request_id':str(uuid4()),'expected_revision':0,'enabled':True}
                changed=await mcp.call_tool('update_obs_alert_monitor',{'request':m})
                assert not changed.is_error and changed.structured_content['result_revision']==1
                assert (await mcp.call_tool('get_alert_settings_request',{'request_id':m['request_id']})).structured_content==changed.structured_content
                assert (await mcp.call_tool('update_obs_alert_monitor',{'request':m})).structured_content==changed.structured_content
                assert ordinary.get('/api/v1/obs-alert-history').json()['enabled']
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert all(x not in out+err for x in (READ,THRESHOLDS,MONITOR))

def test_user_and_agent_updates_share_revision_fence(tmp_path,monkeypatch):
    _,engine,ordinary,api=setup(tmp_path,monkeypatch)
    try:
        data=threshold();user={key:value for key,value in data.items() if key!='request_id'}
        user['disk_warning_mib']=4096
        with ThreadPoolExecutor(max_workers=2) as pool:
            agent=pool.submit(api.post,BASE,headers=auth(THRESHOLDS),json=data)
            human=pool.submit(ordinary.put,'/api/v1/alert-thresholds',json=user)
            replies=[agent.result(),human.result()]
        assert sorted(r.status_code for r in replies)==[200,409]
        current=ordinary.get('/api/v1/alert-thresholds').json()
        assert current['revision']==1 and current['disk_warning_mib'] in (2048,4096)
        request={'request_id':str(uuid4()),'expected_revision':0,'enabled':True}
        with ThreadPoolExecutor(max_workers=2) as pool:
            agent=pool.submit(api.post,OBS,headers=auth(MONITOR),json=request)
            human=pool.submit(ordinary.put,'/api/v1/obs-alert-history/settings',json={'enabled':True,'expected_revision':0})
            replies=[agent.result(),human.result()]
        assert sorted(r.status_code for r in replies)==[200,409]
        assert ordinary.get('/api/v1/obs-alert-history').json()['revision']==1
    finally:engine.dispose()
