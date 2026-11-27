from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
import sqlite3
from fastapi.testclient import TestClient
from newsrs import obs_alert_history,obs_metrics
from newsrs.backup_bundle import create_backup,restore_backup
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_obs_metrics import snapshot,system

def gpu(now,*,observed=None,util=40,used=250,total=1000):
    value=system(now);value['gpu']={'source':'syntetický zdroj','devices':[{'index':0,'name':'syntetická GPU','utilization_percent':util,'memory_used_bytes':used,'memory_total_bytes':total}]}
    if observed is not None:value['gpu']['observed_at']=observed.isoformat()
    return value

def test_gpu_values_reject_stale_independent_clock_and_invalid_data():
    now=datetime.now(timezone.utc); good=gpu(now)
    assert obs_metrics.gpu_values(good,now)==(40,25)
    assert obs_metrics.gpu_values(gpu(now,util=0,used=0),now)==(0,0)
    assert obs_metrics.gpu_values(gpu(now,observed=now-timedelta(seconds=13)),now)==(None,None)
    assert obs_metrics.gpu_values(gpu(now,observed=now+timedelta(seconds=3)),now)==(None,None)
    assert obs_metrics.gpu_values(gpu(now-timedelta(seconds=16)),now)==(None,None)
    assert obs_metrics.gpu_values(gpu(now,util=True,used=2000),now)==(None,None)
    assert obs_metrics.gpu_values(gpu(now,total=0),now)==(40,None)
    good['gpu']['devices'].append(good['gpu']['devices'][0].copy())
    assert obs_metrics.gpu_values(good,now)==(None,None)
    good['gpu']['devices']=[{'index':1,'utilization_percent':20}]
    assert obs_metrics.gpu_values(good,now)==(None,None)

def test_gpu_collection_gaps_aggregation_and_backup(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    ui=TestClient(app);clock=[datetime.now(timezone.utc).replace(microsecond=0)-timedelta(seconds=25)];ticks=[100.0]
    monkeypatch.setattr(obs_alert_history,'now',lambda:clock[0]);monkeypatch.setattr(obs_alert_history,'time',SimpleNamespace(monotonic=lambda:ticks[0]))
    from newsrs.system_metrics import collector
    samples=[gpu(clock[0])];monkeypatch.setattr(collector,'get',lambda:samples[0])
    async def broker():return snapshot(clock[0])
    monkeypatch.setattr(obs_alert_history,'get_broker_snapshot',broker)
    assert ui.put('/api/v1/obs-alert-history/settings',json={'enabled':True,'expected_revision':0}).status_code==200
    observer=obs_alert_history.Observer();assert observer.observe()
    clock[0]+=timedelta(seconds=10);ticks[0]+=10;samples[0]=gpu(clock[0],observed=clock[0]-timedelta(seconds=20));assert observer.observe()
    history=ui.get('/api/v1/obs-metrics?minutes=60&bucket_seconds=10').json()['samples']
    assert [x['gpu_percent'] for x in history]==[40,None] and [x['gpu_memory_percent'] for x in history]==[25,None]
    assert history[1]['cpu_percent']==25 and history[1]['memory_percent']==75
    archive=tmp_path/'gpu.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as c:
        assert c.execute('SELECT gpu_percent,gpu_memory_percent FROM obs_metric_samples ORDER BY id').fetchall()==[(40,25),(None,None)]

def test_old_backup_restores_unknown_gpu_values(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));db=tmp_path/'newsrs.sqlite3';upgrade_database(db)
    stamp=datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')
    from uuid import uuid4
    with sqlite3.connect(db) as c:
        c.execute('INSERT INTO obs_metric_samples(observed_at,segment,state,cpu_percent) VALUES(?,?,?,?)',(stamp,str(uuid4()),'unavailable',10))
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
        c.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_memory_percent');c.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_percent')
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0068_agent_prompt_imports'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0068_agent_prompt_imports');restore_backup(archive,tmp_path/'restored')
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as c:
        assert c.execute('SELECT cpu_percent,gpu_percent,gpu_memory_percent FROM obs_metric_samples').fetchall()==[(10,None,None)]

def test_real_mcp_reads_gpu_history_with_missing_values(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    token='4'*43
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));monkeypatch.setenv('NEWSRS_AGENT_OBS_METRICS_TOKEN',token)
    db=tmp_path/'newsrs.sqlite3';upgrade_database(db);ui=TestClient(app)
    assert ui.put('/api/v1/obs-alert-history/settings',json={'enabled':True,'expected_revision':0}).status_code==200
    now=datetime.fromtimestamp((int(time.time())//10-1)*10+1,timezone.utc);sampler=obs_metrics.Sampler();sample=sampler.sample(snapshot(now),gpu(now),now,100)
    next_time=now+timedelta(seconds=5);second=sampler.sample(snapshot(next_time,15000,150000,6,800),None,next_time,105)
    repeated=sampler.sample(snapshot(next_time,15000,150000,6,800),None,now+timedelta(seconds=10),110)
    engine=create_sqlite_engine(db)
    try:
        with Session(engine) as session:
            assert obs_metrics.record(session,1,sample,now)
            assert obs_metrics.record(session,1,second,next_time)
            assert obs_metrics.record(session,1,repeated,now+timedelta(seconds=10))
    finally:engine.dispose()
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs-metrics',headers={'Authorization':'Bearer '+token}),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_METRICS_TOKEN':token,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_METRICS'})
        async def exercise():
            async with Client(params) as mcp:
                result=await mcp.call_tool('get_obs_metrics',{'minutes':60,'bucket_seconds':10})
                assert not result.is_error and result.structured_content['max_samples']==65000
                assert result.structured_content['samples'][0]['gpu_percent']==40
                assert result.structured_content['samples'][0]['gpu_memory_percent']==25
                assert result.structured_content['samples'][0]['bitrate_kbps']==80
                coverage=result.structured_content['samples'][0]['coverage']
                assert result.structured_content['samples'][0]['samples']==2
                assert coverage['gpu_percent']==1 and coverage['bitrate_kbps']==1 and coverage['frame_deltas']==1
                assert result.structured_content['samples'][1]['state']=='unavailable'
                assert result.structured_content['samples'][1]['fps'] is None
                assert result.structured_content['samples'][1]['coverage']['fps']==0
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10)
    assert token not in out+err

def test_invalid_gpu_observation_blocks_backup(tmp_path,monkeypatch):
    import pytest
    from uuid import uuid4
    from newsrs.backup_bundle import BackupError
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));db=tmp_path/'newsrs.sqlite3';upgrade_database(db)
    stamp=datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')
    with sqlite3.connect(db) as c:
        c.execute('PRAGMA ignore_check_constraints=ON')
        c.execute('INSERT INTO obs_metric_samples(observed_at,segment,state,gpu_percent) VALUES(?,?,?,?)',(stamp,str(uuid4()),'unavailable',101))
    with pytest.raises((BackupError,RuntimeError)):create_backup(tmp_path,tmp_path/'bad.zip')
