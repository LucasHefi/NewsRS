from datetime import datetime, timedelta, timezone
import sqlite3
import pytest
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from newsrs import obs_alert_history, obs_metrics
from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database


def test_aggregate_exposes_partial_coverage_without_fabricating_values():
    from uuid import uuid4
    import json
    segment=str(uuid4());stamp=datetime.now(timezone.utc).replace(second=0,microsecond=0)
    base={'segment':segment,'state':'active','bitrate_kbps':None,'fps':None,'skipped_delta':None,'frames_delta':None,
          'cpu_percent':None,'memory_percent':None,'gpu_percent':None,'gpu_memory_percent':None}
    rows=[{**base,'observed_at':(stamp+timedelta(seconds=seconds)).isoformat(),**values} for seconds,values in [
        (1,{'fps':30,'cpu_percent':20}),
        (11,{'bitrate_kbps':1000,'fps':60,'skipped_delta':2,'frames_delta':100,'memory_percent':40}),
        (21,{'bitrate_kbps':2000,'cpu_percent':40,'skipped_delta':0,'frames_delta':200})]]
    result=obs_metrics.aggregate(rows,60)[0]
    assert result['samples']==3 and result['bitrate_kbps']==1500 and result['fps']==45
    assert result['skipped_delta']==2 and result['frames_delta']==300
    assert result['coverage']=={'bitrate_kbps':2,'fps':2,'frame_deltas':2,'cpu_percent':2,'memory_percent':1,'gpu_percent':0,'gpu_memory_percent':0}
    assert result['gpu_percent'] is None and result['gpu_memory_percent'] is None
    obs_metrics.MetricBucket.model_validate_json(json.dumps(result))
    with pytest.raises(ValueError):
        obs_metrics.MetricBucket.model_validate_json(json.dumps({**result,'coverage':{**result['coverage'],'fps':0}}))
    with pytest.raises(ValueError):
        obs_metrics.MetricBucket.model_validate_json(json.dumps({**result,'state':'unavailable','bitrate_kbps':None,'skipped_delta':None,'frames_delta':None,
            'coverage':{**result['coverage'],'bitrate_kbps':0,'frame_deltas':0}}))
    with pytest.raises(ValueError):
        obs_metrics.MetricBucket.model_validate_json(json.dumps({**result,'frames_delta':60001}))
    history={'retention_days':7,'max_samples':10,'bucket_seconds':60,'observed_until':stamp.isoformat(),
             'source':'OBS broker a místní systém','samples':[result]}
    obs_metrics.MetricHistory.model_validate_json(json.dumps(history))
    for broken in ({'max_samples':2},{'observed_until':stamp.replace(tzinfo=None).isoformat()},
                   {'samples':[{**result,'start':(stamp+timedelta(seconds=1)).isoformat()}]}):
        with pytest.raises(ValueError): obs_metrics.MetricHistory.model_validate_json(json.dumps({**history,**broken}))


def snapshot(now, duration=10000, size=100000, skipped=5, frames=500, active=True, reconnecting=False):
    return {'checked_at':now.isoformat(), 'active':active, 'reconnecting':reconnecting, 'duration_ms':duration,
            'output_bytes':size, 'skipped_frames':skipped, 'total_frames':frames, 'render_stats':{'active_fps':59.9}}


def system(now):
    return {'observed_at':now.isoformat(), 'cpu':{'utilization_percent':25}, 'memory':{'values':{'total_bytes':1000,'used_estimate_bytes':750}}}


def test_sampler_resets_on_failure_restart_counters_and_clock_gaps():
    start = datetime.now(timezone.utc); sampler = obs_metrics.Sampler()
    first = sampler.sample(snapshot(start), system(start), start, 100)
    assert first['bitrate_kbps'] is None and first['skipped_delta'] is None and first['cpu_percent'] == 25 and first['memory_percent'] == 75
    assert obs_metrics.system_values({'observed_at':start.isoformat(), 'cpu':{'utilization_percent':33}, 'memory':{'values':None}}, start) == (33, None)
    later = start + timedelta(seconds=10)
    second = sampler.sample(snapshot(later, 20000, 200000, 7, 1100), system(later), later, 110)
    assert second['segment'] == first['segment'] and second['bitrate_kbps'] == 80
    assert (second['skipped_delta'], second['frames_delta']) == (2, 600)
    reset = start + timedelta(seconds=20)
    third = sampler.sample(snapshot(reset, 100, 100, 0, 0), system(start), reset, 120)
    assert third['segment'] != second['segment'] and third['bitrate_kbps'] is None and third['cpu_percent'] is None
    failed = sampler.sample(None, system(reset), reset, 121)
    assert failed['state'] == 'unavailable' and failed['fps'] is None and failed['bitrate_kbps'] is None
    failed_again_at = reset + timedelta(seconds=5)
    failed_again = sampler.sample(None, None, failed_again_at, 126)
    assert failed_again['segment'] == failed['segment']
    after = start + timedelta(seconds=30)
    resumed = sampler.sample(snapshot(after, 10100, 100100, 1, 600), None, after, 130)
    assert resumed['bitrate_kbps'] is None and resumed['cpu_percent'] is None and resumed['segment'] != failed['segment']
    restart = obs_metrics.Sampler().sample(snapshot(after, 10100, 100100, 1, 600), None, after, 130)
    assert restart['bitrate_kbps'] is None
    backward = sampler.sample(snapshot(start, 20100, 200100, 2, 1200), system(start), start, 140)
    assert backward['bitrate_kbps'] is None and backward['segment'] != resumed['segment']


def test_suspend_like_gap_and_clock_rollback_are_preserved_in_history(tmp_path, monkeypatch):
    """Simulate stopped monotonic time and a wall-clock rollback; do not suspend the host."""
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    database=tmp_path/'newsrs.sqlite3'; upgrade_database(database)
    client=TestClient(app)
    assert client.put('/api/v1/obs-alert-history/settings',json={'enabled':True,'expected_revision':0}).status_code==200
    start=datetime.now(timezone.utc).replace(microsecond=0)-timedelta(minutes=5)
    # Simulate a two-minute suspend where CLOCK_MONOTONIC barely advances,
    # followed by a backwards wall-clock adjustment and recovery.
    elapsed=[(0,100),(10,110),(130,111),(140,121),(90,131),(100,141),(110,151)]
    sampler=obs_metrics.Sampler(); samples=[]
    engine=create_sqlite_engine(database)
    try:
        for index,(wall,mono) in enumerate(elapsed):
            now=start+timedelta(seconds=wall)
            item=sampler.sample(snapshot(now,10000+index*10000,100000+index*100000,index,500+index*600),None,now,mono)
            samples.append(item)
            with Session(engine) as session: assert obs_metrics.record(session,1,item,now)
        assert [row['bitrate_kbps'] for row in samples]==[None,80,None,80,None,None,80]
        assert samples[1]['segment']==samples[0]['segment']
        assert samples[2]['segment']!=samples[1]['segment'] and samples[3]['segment']==samples[2]['segment']
        assert samples[4]['segment']!=samples[3]['segment'] and samples[5]['segment']!=samples[4]['segment']
        assert samples[6]['segment']==samples[5]['segment']
        response=client.get('/api/v1/obs-metrics?minutes=10&bucket_seconds=10')
        assert response.status_code==200
        rows=response.json()['samples']
        assert len(rows)==7 and [row['bitrate_kbps'] for row in rows]==[None,80,None,80,None,None,80]
        assert rows[2]['skipped_delta'] is None and rows[4]['skipped_delta'] is None
        assert rows[2]['coverage']['bitrate_kbps']==0 and rows[4]['coverage']['frame_deltas']==0
    finally:
        engine.dispose();client.close()


def test_independent_skipped_counter_reset_and_impossible_delta_break_segment():
    start = datetime.now(timezone.utc).replace(microsecond=0)
    sampler = obs_metrics.Sampler()
    values = [(5, 100), (6, 250), (1, 400), (2, 550), (202, 700), (203, 30701), (204, 30851)]
    samples = []
    for index, (skipped, frames) in enumerate(values):
        now = start + timedelta(seconds=5 * index)
        samples.append(sampler.sample(snapshot(now, 1000 + 5000 * index, 10 + 500000 * index, skipped, frames), None, now, 100 + 5 * index))
    assert [item['bitrate_kbps'] for item in samples] == [None, 800.0, None, 800.0, None, None, 800.0]
    assert [(item['skipped_delta'], item['frames_delta']) for item in samples] == [
        (None, None), (1, 150), (None, None), (1, 150), (None, None), (None, None), (1, 150)]
    assert samples[0]['segment'] == samples[1]['segment']
    assert samples[2]['segment'] != samples[1]['segment'] and samples[3]['segment'] == samples[2]['segment']
    assert samples[4]['segment'] != samples[3]['segment'] and samples[5]['segment'] != samples[4]['segment']
    assert samples[6]['segment'] == samples[5]['segment']


def test_background_collection_aggregation_and_backup_restore(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path/'newsrs.sqlite3')
    client = TestClient(app); clock = [datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=25)]; monotonic = [100.0]
    monkeypatch.setattr(obs_alert_history, 'now', lambda: clock[0])
    monkeypatch.setattr(obs_alert_history, 'time', SimpleNamespace(monotonic=lambda: monotonic[0]))
    from newsrs.system_metrics import collector
    monkeypatch.setattr(collector, 'get', lambda: system(clock[0]))
    current = [snapshot(clock[0])]
    async def broker(): return current[0]
    monkeypatch.setattr(obs_alert_history, 'get_broker_snapshot', broker)
    assert client.put('/api/v1/obs-alert-history/settings', json={'enabled':True, 'expected_revision':0}).status_code == 200
    observer = obs_alert_history.Observer(); assert observer.observe()
    clock[0] += timedelta(seconds=10); monotonic[0] += 10
    current[0] = snapshot(clock[0], 20000, 200000, 7, 1100); assert observer.observe()
    clock[0] += timedelta(seconds=10); monotonic[0] += 10
    async def unavailable(): raise RuntimeError('broker unavailable')
    monkeypatch.setattr(obs_alert_history, 'get_broker_snapshot', unavailable); assert observer.observe()
    response = client.get('/api/v1/obs-metrics?minutes=60&bucket_seconds=60')
    assert response.status_code == 200 and response.headers['cache-control'] == 'private, no-store'
    samples = response.json()['samples']
    assert any(row['bitrate_kbps'] == 80 and row['skipped_delta'] == 2 for row in samples)
    assert any(row['state'] == 'unavailable' and row['bitrate_kbps'] is None for row in samples)
    from newsrs.agent_audio_api import app as agent_app
    monkeypatch.setenv('NEWSRS_AGENT_OBS_METRICS_TOKEN', '4' * 43)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN', 'j' * 43)
    agent = TestClient(agent_app, base_url='http://127.0.0.1:18766', client=('127.0.0.1', 1234))
    assert agent.get('/api/v1/obs-metrics', headers={'Authorization':'Bearer ' + 'j' * 43}).status_code == 403
    assert agent.get('/api/v1/obs-metrics', headers={'Authorization':'Bearer ' + '4' * 43}).status_code == 200
    archive = tmp_path/'metrics.zip'; create_backup(tmp_path, archive)
    restored = tmp_path/'restored'; restore_backup(archive, restored)
    with sqlite3.connect(restored/'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM obs_metric_samples').fetchone() == (3,)
    assert client.put('/api/v1/obs-alert-history/settings', json={'enabled':False, 'expected_revision':1}).status_code == 200
    engine = create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            item = obs_metrics.Sampler().sample(snapshot(clock[0]), None, clock[0], 150)
            assert not obs_metrics.record(session, 1, item, clock[0])
    finally: engine.dispose()


def test_restore_0051_adds_empty_metrics_without_losing_style(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    database = tmp_path/'newsrs.sqlite3'; upgrade_database(database)
    client = TestClient(app)
    from uuid import uuid4
    style = client.post('/api/v1/music/styles', json={'id':str(uuid4()), 'name':'Styl','instruction':'hudba'}).json()
    with sqlite3.connect(database) as db:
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
        db.execute('DROP TABLE agent_stream_control_requests')
        db.execute('DROP TABLE agent_stream_control_policy')
        db.execute('DROP TABLE agent_obs_video_requests')
        db.execute('DROP TABLE agent_obs_video_policy')
        db.execute('DROP TABLE agent_lyric_review_requests')
        db.execute('DROP TABLE agent_lyric_review_policy')
        db.execute('DROP TABLE agent_playlist_entry_requests')
        db.execute('DROP TABLE agent_playlist_entry_policy')
        db.execute('DROP TABLE agent_article_requests')
        db.execute('DROP TABLE agent_article_policy')
        db.execute('DROP TABLE agent_prompt_metadata_requests')
        db.execute('DROP TRIGGER prompt_metadata_version_changed')
        db.execute('DROP TABLE prompt_metadata_versions')
        db.execute('DROP TABLE agent_playlist_rule_requests')
        db.execute('DROP TABLE agent_playlist_policy')
        db.execute('DROP TABLE agent_track_reviews')
        db.execute('DROP TABLE agent_review_policy')
        db.execute('ALTER TABLE lyric_generations DROP COLUMN creation_set_revision_id')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN creation_set_revision_id')
        db.execute('DROP TABLE creation_set_revisions')
        db.execute('DROP TABLE creation_sets')
        db.execute('DROP TABLE obs_metric_samples')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0051_music_styles'")
    archive = tmp_path/'old.zip'; create_backup(tmp_path, archive, source_schema='0051_music_styles')
    restored = tmp_path/'restored'; restore_backup(archive, restored)
    with sqlite3.connect(restored/'newsrs.sqlite3') as db:
        assert db.execute('SELECT instruction FROM music_style_revisions WHERE id=?', (style['id'],)).fetchone() == ('hudba',)
        assert db.execute('SELECT count(*) FROM obs_metric_samples').fetchone() == (0,)


def test_retention_removes_old_samples_and_missing_system_does_not_hide_obs(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path)); upgrade_database(tmp_path/'newsrs.sqlite3')
    client = TestClient(app)
    assert client.put('/api/v1/obs-alert-history/settings', json={'enabled':True, 'expected_revision':0}).status_code == 200
    start = datetime.now(timezone.utc).replace(microsecond=0)
    from newsrs.system_metrics import collector
    def broken_system(): raise RuntimeError('unavailable')
    monkeypatch.setattr(collector, 'get', broken_system)
    async def broker(): return snapshot(start)
    monkeypatch.setattr(obs_alert_history, 'get_broker_snapshot', broker)
    monkeypatch.setattr(obs_alert_history, 'now', lambda: start)
    assert obs_alert_history.Observer().observe()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        assert db.execute('SELECT state,fps,cpu_percent FROM obs_metric_samples').fetchone() == ('active',59.9,None)
        old = (start - timedelta(days=8)).isoformat(timespec='microseconds').replace('+00:00','Z')
        db.execute('UPDATE obs_metric_samples SET observed_at=?', (old,))
    engine = create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        sample = obs_metrics.Sampler().sample(snapshot(start), None, start, 100)
        with Session(engine) as session: assert obs_metrics.record(session, 1, sample, start)
    finally: engine.dispose()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM obs_metric_samples').fetchone() == (1,)
        db.execute('UPDATE obs_metric_samples SET observed_at=?', (old,))
    assert client.put('/api/v1/obs-alert-history/settings', json={'enabled':False, 'expected_revision':1}).status_code == 200
    assert obs_alert_history.Observer().observe() is False
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM obs_metric_samples').fetchone() == (0,)


def test_bitrate_uses_observation_time_and_rejects_reused_or_delayed_source():
    start=datetime.now(timezone.utc).replace(microsecond=0)
    sampler=obs_metrics.Sampler()
    first=sampler.sample(snapshot(start,10000,100000,0,600),None,start,100)
    # The broker's second observation is four seconds older than its delivery.
    checked=start+timedelta(seconds=6)
    delayed=sampler.sample(snapshot(checked,16000,160000,1,960),None,start+timedelta(seconds=10),110)
    assert delayed['segment']==first['segment'] and delayed['bitrate_kbps']==80
    assert (delayed['skipped_delta'],delayed['frames_delta'])==(1,360)
    # A cached response cannot represent another elapsed interval.
    duplicate=sampler.sample(snapshot(checked,26000,260000,2,1560),None,start+timedelta(seconds=20),120)
    assert duplicate['segment']!=delayed['segment'] and duplicate['bitrate_kbps'] is None
    assert duplicate['skipped_delta'] is None and duplicate['frames_delta'] is None
    # A plausible but heavily delayed source clock is also discontinuous.
    late=sampler.sample(snapshot(start+timedelta(seconds=8),28000,280000,2,1680),None,start+timedelta(seconds=21),121)
    assert late['segment']!=duplicate['segment'] and late['bitrate_kbps'] is None

@pytest.mark.parametrize('active,reconnecting,state',[(True,False,'active'),(False,False,'inactive'),(True,True,'reconnecting')])
def test_repeated_broker_observation_is_unknown_until_new_source_time(active,reconnecting,state):
    start=datetime.now(timezone.utc).replace(microsecond=0)
    sampler=obs_metrics.Sampler()
    first=sampler.sample(snapshot(start,active=active,reconnecting=reconnecting),None,start,100)
    assert first['state']==state and first['fps']==59.9
    for seconds in (10,20):
        current=start+timedelta(seconds=seconds)
        cached=sampler.sample(snapshot(start,active=active,reconnecting=reconnecting),None,current,100+seconds)
        assert cached['state']=='unavailable' and cached['fps'] is None
        assert cached['bitrate_kbps'] is None and cached['skipped_delta'] is None
    current=start+timedelta(seconds=25)
    resumed=sampler.sample(snapshot(current,active=active,reconnecting=reconnecting),None,current,125)
    assert resumed['state']==state and resumed['fps']==59.9 and resumed['bitrate_kbps'] is None
    assert resumed['segment']!=cached['segment']

def test_backwards_source_time_opens_new_epoch_without_reusing_fps():
    start=datetime.now(timezone.utc).replace(microsecond=0);sampler=obs_metrics.Sampler()
    assert sampler.sample(snapshot(start),None,start,100)['fps']==59.9
    rollback=start-timedelta(seconds=10)
    sample=sampler.sample(snapshot(rollback),None,rollback,110)
    assert sample['state']=='unavailable' and sample['fps'] is None
    next_time=rollback+timedelta(seconds=5)
    resumed=sampler.sample(snapshot(next_time),None,next_time,115)
    assert resumed['state']=='active' and resumed['fps']==59.9 and resumed['bitrate_kbps'] is None

def test_out_of_order_source_does_not_reset_watermark():
    start=datetime.now(timezone.utc).replace(microsecond=0);sampler=obs_metrics.Sampler()
    checked=start+timedelta(seconds=10)
    assert sampler.sample(snapshot(checked),None,checked,100)['state']=='active'
    delayed=sampler.sample(snapshot(start+timedelta(seconds=5)),None,start+timedelta(seconds=20),110)
    repeated=sampler.sample(snapshot(checked),None,start+timedelta(seconds=25),115)
    assert delayed['state']==repeated['state']=='unavailable'
    assert delayed['fps'] is None and repeated['fps'] is None
    fresh=start+timedelta(seconds=30)
    assert sampler.sample(snapshot(fresh),None,fresh,120)['state']=='active'


def test_delayed_broker_metrics_reach_ui_and_agent_api(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    start=datetime.now(timezone.utc).replace(microsecond=0)-timedelta(seconds=30)
    clock=[start];monotonic=[100.0];current=[snapshot(start,10000,100000,0,600)]
    monkeypatch.setattr(obs_alert_history,'now',lambda:clock[0])
    monkeypatch.setattr(obs_alert_history,'time',SimpleNamespace(monotonic=lambda:monotonic[0]))
    async def broker():return current[0]
    monkeypatch.setattr(obs_alert_history,'get_broker_snapshot',broker)
    from newsrs.system_metrics import collector
    monkeypatch.setattr(collector,'get',lambda:system(clock[0]))
    ui=TestClient(app)
    assert ui.put('/api/v1/obs-alert-history/settings',json={'enabled':True,'expected_revision':0}).status_code==200
    observer=obs_alert_history.Observer();assert observer.observe()
    clock[0]=start+timedelta(seconds=10);monotonic[0]=110.0
    current[0]=snapshot(start+timedelta(seconds=6),16000,160000,1,960)
    assert observer.observe()
    # A second delivery of the same broker observation must create an
    # unavailable segment, not another FPS sample or an active state.
    clock[0]=start+timedelta(seconds=20);monotonic[0]=120.0
    assert observer.observe()
    response=ui.get('/api/v1/obs-metrics?minutes=1&bucket_seconds=10')
    assert response.status_code==200
    assert any(row['bitrate_kbps']==80 and row['skipped_delta']==1 for row in response.json()['samples'])
    assert any(row['state']=='unavailable' and row['fps'] is None and row['coverage']['fps']==0 for row in response.json()['samples'])
    from newsrs.agent_audio_api import app as agent_app
    monkeypatch.setenv('NEWSRS_AGENT_OBS_METRICS_TOKEN','4'*43)
    agent=TestClient(agent_app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234))
    response=agent.get('/api/v1/obs-metrics?minutes=1&bucket_seconds=10',headers={'Authorization':'Bearer '+'4'*43})
    assert response.status_code==200 and any(row['bitrate_kbps']==80 for row in response.json()['samples'])
    assert any(row['state']=='unavailable' and row['fps'] is None and row['coverage']['fps']==0 for row in response.json()['samples'])
    agent.close();ui.close()


def test_seven_day_capacity_and_count_limit_with_full_history(tmp_path,monkeypatch):
    """Exercise real SQLite retention and API aggregation at normal collection scale."""
    from uuid import uuid4
    from newsrs.alert_history import timestamp
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));database=tmp_path/'newsrs.sqlite3';upgrade_database(database)
    end=datetime.now(timezone.utc).replace(microsecond=0)-timedelta(seconds=5)
    count=7*24*60*60//obs_alert_history.POLL_SECONDS
    assert count <= obs_metrics.MAX_SAMPLES
    segment=str(uuid4());old=timestamp((end-timedelta(days=8)).isoformat())
    sql='INSERT INTO obs_metric_samples(observed_at,segment,state,bitrate_kbps,fps,skipped_delta,frames_delta) VALUES (?,?,?,?,?,?,?)'
    with sqlite3.connect(database) as db:
        db.execute(sql,(old,segment,'active',100.,30.,0,300))
        db.executemany(sql,((timestamp((end-timedelta(seconds=(count-1-i)*obs_alert_history.POLL_SECONDS)).isoformat()),segment,'active',100.,30.,0,300) for i in range(count)))
    engine=create_sqlite_engine(database)
    try:
        with Session(engine) as session:obs_metrics.prune(session,end)
        with sqlite3.connect(database) as db:
            assert db.execute('SELECT count(*) FROM obs_metric_samples').fetchone()[0]==count
            assert db.execute('SELECT min(observed_at) FROM obs_metric_samples').fetchone()[0]!=old
        with TestClient(app) as ui:
            response=ui.get('/api/v1/obs-metrics?minutes=10080&bucket_seconds=3600')
            assert response.status_code==200
            data=response.json();assert data['max_samples']==obs_metrics.MAX_SAMPLES
            assert sum(row['samples'] for row in data['samples'])==count
            assert len(data['samples'])<=169 and all(row['bitrate_kbps']==100. for row in data['samples'])
        extra=obs_metrics.MAX_SAMPLES-count+1
        with sqlite3.connect(database) as db:
            db.executemany(sql,((timestamp(end.isoformat()),segment,'active',100.,30.,0,300) for _ in range(extra)))
        with Session(engine) as session:obs_metrics.prune(session,end)
        with sqlite3.connect(database) as db:
            assert db.execute('SELECT count(*) FROM obs_metric_samples').fetchone()[0]==obs_metrics.MAX_SAMPLES
            assert db.execute('SELECT min(id) FROM obs_metric_samples').fetchone()[0]==3
        with TestClient(app) as ui:
            response=ui.get('/api/v1/obs-metrics?minutes=10080&bucket_seconds=3600')
            assert response.status_code==200 and sum(row['samples'] for row in response.json()['samples'])==obs_metrics.MAX_SAMPLES
    finally:engine.dispose()


def test_sampler_breaks_segment_for_impossible_frame_counts():
    start=datetime.now(timezone.utc);sampler=obs_metrics.Sampler()
    first=sampler.sample(snapshot(start),system(start),start,100)
    bad_at=start+timedelta(seconds=10)
    bad=sampler.sample(snapshot(bad_at,skipped=501,frames=500),system(bad_at),bad_at,110)
    assert bad['state']=='unavailable' and bad['bitrate_kbps'] is None and bad['skipped_delta'] is None
    recovered_at=start+timedelta(seconds=20)
    recovered=sampler.sample(snapshot(recovered_at,skipped=6,frames=600),system(recovered_at),recovered_at,120)
    assert recovered['segment']!=first['segment'] and recovered['bitrate_kbps'] is None
