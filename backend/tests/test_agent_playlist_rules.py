from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue
from newsrs.backup_bundle import create_backup, restore_backup

READ = 'p'*43
WRITE = 'g'*43


def setup(tmp_path, monkeypatch):
    database, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_RULES_WRITE_TOKEN', WRITE)
    return database, engine, ordinary, client()


def body():
    return {'request_id':str(uuid4()), 'expected_revision':0, 'repeat':True, 'skip_invalid':True, 'auto_add_approved':True}


def test_review_idempotence_permissions_and_restore(tmp_path, monkeypatch):
    _, engine, ordinary, api = setup(tmp_path, monkeypatch)
    try:
        assert ordinary.get('/api/v1/agent-playlist-rules/settings').json() == {'revision':0,'mode':'review'}
        assert api.get('/api/v1/playlist/rules/agent-policy', headers=auth(READ)).json()['mode'] == 'review'
        request=body(); url='/api/v1/playlist/rules/requests'
        assert api.post(url, headers=auth(READ), json=request).status_code == 403
        assert api.get(url+'/'+request['request_id'], headers=auth(WRITE)).status_code == 403
        first=api.post(url, headers=auth(WRITE), json=request)
        assert first.status_code == 200 and first.json()['status'] == 'pending'
        assert api.post(url, headers=auth(WRITE), json=request).json() == first.json()
        assert api.post(url, headers=auth(WRITE), json={**request,'repeat':False}).status_code == 409
        assert ordinary.get('/api/v1/playlist/rules').json()['revision'] == 0
        ordinary_url='/api/v1/agent-playlist-rules/requests/'+request['request_id']
        accepted=ordinary.post(ordinary_url+'/accept')
        assert accepted.status_code == 200 and accepted.json()['result_revision'] == 1
        assert ordinary.post(ordinary_url+'/accept').json() == accepted.json()
        assert ordinary.post(ordinary_url+'/reject').status_code == 409
        assert api.get(url+'/'+request['request_id'], headers=auth(READ)).json() == accepted.json()
        assert ordinary.get('/api/v1/playlist/rules').json() == {'repeat':True,'skip_invalid':True,'auto_add_approved':True,'revision':1}
        archive=tmp_path/'backup.zip'; create_backup(tmp_path, archive)
        restored=tmp_path/'restored'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert ordinary.get(ordinary_url).json() == accepted.json()
    finally: engine.dispose()


def test_direct_policy_concurrent_and_stale_request(tmp_path, monkeypatch):
    _, engine, ordinary, api = setup(tmp_path, monkeypatch)
    try:
        url='/api/v1/playlist/rules/requests'; request=body()
        assert api.post(url, headers=auth(WRITE), json=request).json()['status'] == 'pending'
        assert ordinary.put('/api/v1/agent-playlist-rules/settings', json={'mode':'direct','expected_revision':0}).status_code == 200
        old='/api/v1/agent-playlist-rules/requests/'+request['request_id']
        assert ordinary.post(old+'/accept').status_code == 409
        assert ordinary.post(old+'/reject').json()['status'] == 'rejected'
        request['request_id']=str(uuid4())
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:api.post(url,headers=auth(WRITE),json=request), range(2)))
        assert all(r.status_code == 200 for r in results)
        assert results[0].json()==results[1].json() and results[0].json()['result_revision']==1
        assert ordinary.get('/api/v1/playlist/rules').json()['revision']==1
        assert api.post(url,headers=auth(WRITE),json={**body(),'expected_revision':0}).status_code==409
    finally: engine.dispose()


def test_old_schema_backup_restores_default_review_policy(tmp_path, monkeypatch):
    database, engine, ordinary, _ = setup(tmp_path, monkeypatch); engine.dispose()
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
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0054_agent_reviews'")
    archive=tmp_path/'old.zip'; create_backup(tmp_path,archive,source_schema='0054_agent_reviews')
    restored=tmp_path/'restored'; restore_backup(archive,restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get('/api/v1/agent-playlist-rules/settings').json() == {'revision':0,'mode':'review'}


def test_review_conflicts_and_concurrent_accept_or_reject(tmp_path, monkeypatch):
    _, engine, ordinary, api = setup(tmp_path, monkeypatch)
    try:
        request=body(); url='/api/v1/playlist/rules/requests'
        assert api.post(url,headers=auth(WRITE),json=request).status_code == 200
        user_url='/api/v1/agent-playlist-rules/requests/'+request['request_id']
        assert ordinary.put('/api/v1/playlist/rules',json={'expected_revision':0,'repeat':False,'skip_invalid':False,'auto_add_approved':False}).status_code==200
        assert ordinary.post(user_url+'/accept').status_code==409
        assert ordinary.post(user_url+'/reject').json()['status']=='rejected'
        request={**body(),'expected_revision':1}
        assert api.post(url,headers=auth(WRITE),json=request).status_code==200
        user_url='/api/v1/agent-playlist-rules/requests/'+request['request_id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(lambda action:ordinary.post(user_url+'/'+action), ['accept','reject']))
        assert sorted(r.status_code for r in outcomes)==[200,409]
        state=ordinary.get(user_url).json()['status']; revision=ordinary.get('/api/v1/playlist/rules').json()['revision']
        assert (state,revision) in [('accepted',2),('rejected',1)]
    finally: engine.dispose()
