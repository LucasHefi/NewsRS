from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue

READ = 'r'*43
WRITE = 'u'*43


def test_prompt_metadata_receipts_and_version_aba(tmp_path, monkeypatch):
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN',READ); monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_WRITE_TOKEN',WRITE)
    api=client()
    try:
        prompt=ordinary.post('/api/v1/prompts', json={'name':'Původní','instruction':'Pokyn'}).json()
        pid=prompt['id']; base='/api/v1/prompts/'+pid
        context=api.get(base+'/metadata-context',headers=auth(READ)).json()
        assert context == {'prompt_id':pid,'revision_id':prompt['current']['id'],'version':0,'name':'Původní','enabled':True}
        request={'request_id':str(uuid4()),'expected_revision_id':context['revision_id'],'expected_version':0,'name':'Změněný','enabled':False}
        assert api.post(base+'/metadata',headers=auth(READ),json=request).status_code == 403
        assert api.get(base+'/metadata-context',headers=auth(WRITE)).status_code == 403
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda _: api.post(base+'/metadata',headers=auth(WRITE),json=request), range(2)))
        assert all(r.status_code==200 for r in responses)
        receipt=responses[0].json(); assert receipt==responses[1].json() and receipt['result_version']==1
        assert api.get('/api/v1/prompt-metadata/requests/'+request['request_id'],headers=auth(READ)).json()==receipt
        assert api.post(base+'/metadata',headers=auth(WRITE),json={**request,'name':'Jiné'}).status_code==409
        assert ordinary.patch(base,json={'name':'Mezistav','enabled':True,'expected_name':'Změněný','expected_enabled':False}).status_code==200
        assert ordinary.patch(base,json={'name':'Změněný','enabled':False,'expected_name':'Mezistav','expected_enabled':True}).status_code==200
        assert api.get(base+'/metadata-context',headers=auth(READ)).json()['version']==3
        stale={**request,'request_id':str(uuid4()),'expected_version':1,'name':'Přepsáno'}
        assert api.post(base+'/metadata',headers=auth(WRITE),json=stale).status_code==409
        archive=tmp_path/'backup.zip'; create_backup(tmp_path,archive)
        restored=tmp_path/'restored'; restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        assert api.get('/api/v1/prompt-metadata/requests/'+request['request_id'],headers=auth(READ)).json()==receipt
        assert api.get(base+'/metadata-context',headers=auth(READ)).json()['version']==3
    finally: engine.dispose()


def test_prior_backup_gets_metadata_trigger(tmp_path, monkeypatch):
    database, engine, _, _, ordinary, *_ = fixture_queue(tmp_path,monkeypatch)
    prompt=ordinary.post('/api/v1/prompts',json={'name':'První','instruction':'Pokyn'}).json()
    engine.dispose()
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
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0055_agent_playlist_rules'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0055_agent_playlist_rules')
    restored=tmp_path/'restored';restore_backup(archive,restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored)); monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN',READ)
    base='/api/v1/prompts/'+prompt['id']; api=client()
    assert api.get(base+'/metadata-context',headers=auth(READ)).json()['version']==0
    assert ordinary.patch(base,json={'name':'Druhý'}).status_code==200
    assert api.get(base+'/metadata-context',headers=auth(READ)).json()['version']==1


def test_preview_has_separate_scope_and_obeys_source_state(tmp_path, monkeypatch):
    _, engine, _, _, ordinary, _, article, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_PROMPTS_PREVIEW_TOKEN','I'*43)
    try:
        prompt=ordinary.post('/api/v1/prompts',json={'name':'P','instruction':'Pokyn'}).json()
        url=f"/api/v1/prompts/{prompt['id']}/preview"; api=client()
        body={'article_id':article['id'],'style':'synteticky'}
        assert api.post(url,headers=auth(READ),json=body).status_code==403
        result=api.post(url,headers=auth('I'*43),json=body)
        assert result.status_code==200 and result.json()['article_revision_id']==article['current_revision_id']
        assert ordinary.patch(f"/api/v1/prompts/{prompt['id']}",json={'enabled':False}).status_code==200
        assert api.post(url,headers=auth('I'*43),json=body).status_code==409
    finally: engine.dispose()
