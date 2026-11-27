from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import sqlite3
from contextlib import nullcontext
from types import SimpleNamespace

from fastapi.testclient import TestClient

from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.job_queue import JobConflict, JobSpec
from test_job_queue import fixture_queue
import pytest


def test_agent_style_revision_id_recovers_after_lost_response_and_restore(tmp_path, monkeypatch):
    from test_agent_audio_api import auth, client as agent_client
    token = 's' * 43
    monkeypatch.setenv('NEWSRS_AGENT_MUSIC_STYLES_WRITE_TOKEN', token)
    data = tmp_path / 'data'; data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    upgrade_database(data / 'newsrs.sqlite3')
    local = TestClient(app); agent = agent_client()
    identifier, revision_id = str(uuid4()), str(uuid4())
    first = local.post('/api/v1/music/styles', json={'id':identifier, 'name':'A', 'instruction':'one'}).json()
    path = '/api/v1/music/styles/' + identifier
    request = {'name':'B', 'description':'', 'instruction':'two', 'enabled':True,
               'expected_revision_id':first['id'], 'request_revision_id':revision_id}
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: agent.put(path, headers=auth(token), json=request), range(2)))
        assert [response.status_code for response in responses] == [200, 200]
        assert responses[0].json() == responses[1].json() == {'id':revision_id, 'style_id':identifier, 'sequence':2}
        assert agent.put(path, headers=auth(token), json={**request, 'instruction':'other'}).status_code == 409
        assert agent.put(path, headers=auth(token), json={**request, 'expected_revision_id':revision_id}).status_code == 409
        assert agent.put(path, headers=auth(token), json={**request, 'request_revision_id':'not-a-uuid'}).status_code == 422
        other_id = str(uuid4())
        other = local.post('/api/v1/music/styles', json={'id':other_id, 'name':'Other', 'instruction':'other'}).json()
        assert agent.put('/api/v1/music/styles/' + other_id, headers=auth(token),
                         json={**request, 'expected_revision_id':other['id']}).status_code == 409
        competing = [{**request, 'expected_revision_id':other['id'], 'request_revision_id':str(uuid4()), 'name':name}
                     for name in ('First', 'Second')]
        with ThreadPoolExecutor(max_workers=2) as pool:
            conflicts = list(pool.map(lambda item: agent.put('/api/v1/music/styles/' + other_id,
                headers=auth(token), json=item), competing))
        assert sorted(response.status_code for response in conflicts) == [200, 409]
        later = local.put(path, json={'name':'C', 'description':'', 'instruction':'three', 'enabled':True,
                                      'expected_revision_id':revision_id})
        assert later.status_code == 200
        assert agent.put(path, headers=auth(token), json=request).json() == responses[0].json()
        assert agent.put(path, headers=auth(token), json={**request, 'request_revision_id':str(uuid4())}).status_code == 409
        archive = tmp_path / 'backup.zip'; create_backup(data, archive)
        restored = tmp_path / 'restored'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert agent.put(path, headers=auth(token), json=request).json() == responses[0].json()
        assert [row['id'] for row in local.get(path + '/revisions').json()] == [later.json()['id'], revision_id, first['id']]
    finally:
        local.close(); agent.close()


def test_style_revisions_conflicts_duplicate_and_backup(tmp_path, monkeypatch):
    data = tmp_path / 'data'; data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    upgrade_database(data / 'newsrs.sqlite3')
    client = TestClient(app)
    identifier = str(uuid4())
    draft = {'id': identifier, 'name': ' Pop ', 'description': ' Jemný ', 'instruction': ' clear vocal ', 'enabled': True}
    created = client.post('/api/v1/music/styles', json=draft)
    assert created.status_code == 201, created.text
    first = created.json()
    assert (first['name'], first['description'], first['instruction'], first['sequence']) == ('Pop', 'Jemný', 'clear vocal', 1)
    assert client.post('/api/v1/music/styles', json=draft).status_code == 409
    path = '/api/v1/music/styles/' + identifier
    changed = {'name': 'Pop', 'description': 'Jemný', 'instruction': 'synth pop', 'enabled': False,
               'expected_revision_id': first['id']}
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.put(path, json=changed), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 409]
    second = next(response.json() for response in responses if response.status_code == 200)
    assert second['sequence'] == 2 and not second['enabled']
    duplicate_id = str(uuid4())
    duplicate = client.post(path + '/duplicate', json={'id': duplicate_id, 'name': 'Kopie', 'expected_revision_id': second['id']})
    assert duplicate.status_code == 201 and duplicate.json()['enabled'] and duplicate.json()['instruction'] == 'synth pop'
    assert [item['instruction'] for item in client.get(path + '/revisions').json()] == ['synth pop', 'clear vocal']
    assert client.get('/api/v1/music/styles/revisions/' + first['id']).json()['instruction'] == 'clear vocal'
    archive = tmp_path / 'backup.zip'; create_backup(data, archive)
    restored = tmp_path / 'restored'; restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert [item['instruction'] for item in client.get(path + '/revisions').json()] == ['synth pop', 'clear vocal']
    assert client.get('/api/v1/music/styles/' + duplicate_id).json()['name'] == 'Kopie'


@pytest.mark.parametrize('engine', ['yue2', 'acestep'])
def test_style_provenance_is_pinned_to_job_and_retry(tmp_path, monkeypatch, engine):
    _, db_engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    identifier = str(uuid4())
    first = client.post('/api/v1/music/styles', json={'id': identifier, 'name': 'Styl', 'instruction': 'original'}).json()
    base = dict(lyric_revision_id=spec.lyric_revision_id, engine=engine, model='test-model',
                duration_seconds=45, seed=42, style='one-job override', style_revision_id=first['id'])
    job, created = queue.enqueue('style-first', JobSpec(**base))
    assert created and job.style == 'one-job override' and job.style_revision_id == first['id']
    updated = client.put('/api/v1/music/styles/' + identifier, json={'name': 'Nový', 'description': '',
        'instruction': 'changed', 'enabled': False, 'expected_revision_id': first['id']}).json()
    with pytest.raises(JobConflict):
        queue.enqueue('stale-style', JobSpec(**base))
    assert queue.enqueue('style-first', JobSpec(**base))[0].id == job.id
    stored = queue.get(job.id)
    assert stored.style == 'one-job override' and stored.style_revision_id == first['id']
    lease = queue.claim(); queue.fail(job.id, lease.token, 'worker_error')
    retry, _ = queue.enqueue('style-retry', JobSpec(**base, retry_of_job_id=job.id))
    assert retry.style_revision_id == first['id'] and retry.style == 'one-job override'
    assert updated['id'] != first['id']
    db_engine.dispose()


def test_old_schema_backup_restores_and_migrates_without_altering_jobs(tmp_path, monkeypatch):
    data = tmp_path / 'old'; data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    database, engine, queue, spec, _, *_ = fixture_queue(data, monkeypatch)
    job, _ = queue.enqueue('old-style-job', JobSpec(spec.lyric_revision_id, 'yue2', 'old-model', 45, 42, style='old input'))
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
        db.execute('DROP TABLE agent_playlist_rule_requests')
        db.execute('DROP TABLE agent_playlist_policy')
        db.execute('DROP TABLE agent_track_reviews')
        db.execute('DROP TABLE agent_review_policy')
        db.execute('ALTER TABLE lyric_generations DROP COLUMN creation_set_revision_id')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN creation_set_revision_id')
        db.execute('DROP TABLE creation_set_revisions')
        db.execute('DROP TABLE creation_sets')
        db.execute('DROP TABLE obs_metric_samples')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN style_revision_id')
        db.execute('DROP TRIGGER music_style_revisions_no_update')
        db.execute('DROP TRIGGER music_style_revisions_no_delete')
        db.execute('DROP TABLE music_style_revisions')
        db.execute('DROP TABLE music_styles')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0050_live_audio_alerts'")
    archive = tmp_path / 'old-backup.zip'
    create_backup(data, archive, source_schema='0050_live_audio_alerts')
    restored = tmp_path / 'restored-old'; restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT style, style_revision_id FROM generation_jobs WHERE id=?', (job.id,)).fetchone() == ('old input', None)
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == ('0125_article_images',)


@pytest.mark.parametrize('model', ['yue2-3b-q8_0', 'acestep-v15-turbo'])
def test_job_api_saves_style_snapshot_and_restores_provenance(tmp_path, monkeypatch, model):
    data = tmp_path / 'data'; data.mkdir(mode=0o700)
    _, engine, _, spec, client, _, _, _, lyric = fixture_queue(data, monkeypatch)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr('newsrs.music_api.license_for_model', lambda *_: True)
    monkeypatch.setattr('newsrs.music_api.runtime_for_model', lambda value: SimpleNamespace(model_id=value))
    monkeypatch.setattr('newsrs.music_api.verified_runtime', lambda _: nullcontext())
    identifier = str(uuid4())
    first = client.post('/api/v1/music/styles', json={'id': identifier, 'name': 'Styl', 'instruction': 'base'}).json()
    payload = {'request_key': str(uuid4()), 'lyric_document_id': lyric['id'], 'lyric_revision_id': spec.lyric_revision_id,
               'model': model, 'style': 'overridden', 'style_revision_id': first['id'], 'duration_seconds': 10, 'steps': 8}
    response = client.post('/api/v1/music/jobs', json=payload)
    assert response.status_code == 200, response.text
    job_id = response.json()['job_id']
    assert client.post('/api/v1/music/jobs', json={**payload, 'style_revision_id': None}).status_code == 409
    assert client.put('/api/v1/music/styles/' + identifier, json={'name':'Nový', 'description':'', 'instruction':'new',
        'enabled':True, 'expected_revision_id':first['id']}).status_code == 200
    assert client.post('/api/v1/music/jobs', json={**payload, 'request_key':str(uuid4())}).status_code == 409
    saved = client.get('/api/v1/music/jobs/' + job_id + '/input').json()
    assert (saved['style'], saved['style_revision_id']) == ('overridden', first['id'])
    from newsrs.agent_audio_api import app as agent_app
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN', 'j' * 43)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_INPUT_TOKEN', '3' * 43)
    agent = TestClient(agent_app, base_url='http://127.0.0.1:18766', client=('127.0.0.1', 1234))
    input_path = '/api/v1/jobs/' + job_id + '/input'
    assert agent.get(input_path, headers={'Authorization':'Bearer ' + 'j' * 43}).status_code == 403
    assert agent.get(input_path, headers={'Authorization':'Bearer ' + '3' * 43}).json()['style_revision_id'] == first['id']
    archive = tmp_path / 'jobs.zip'; create_backup(data, archive)
    restored = tmp_path / 'restored'; restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    recovered = client.get('/api/v1/music/jobs/' + job_id + '/input').json()
    assert (recovered['style'], recovered['style_revision_id']) == ('overridden', first['id'])
    assert client.get('/api/v1/music/styles/revisions/' + first['id']).json()['instruction'] == 'base'
    engine.dispose()


def test_agent_style_permissions_are_separate_and_complete(tmp_path, monkeypatch):
    from newsrs.agent_audio_api import app as agent_app
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    monkeypatch.setenv('NEWSRS_AGENT_MUSIC_STYLES_TOKEN', '1' * 43)
    monkeypatch.setenv('NEWSRS_AGENT_MUSIC_STYLES_WRITE_TOKEN', '2' * 43)
    agent = TestClient(agent_app, base_url='http://127.0.0.1:18766', client=('127.0.0.1', 1234))
    read = {'Authorization':'Bearer ' + '1' * 43}; write = {'Authorization':'Bearer ' + '2' * 43}
    path = '/api/v1/music/styles'; identifier = str(uuid4())
    content = {'id':identifier, 'name':'Styl', 'instruction':'ambient'}
    assert agent.post(path, headers=read, json=content).status_code == 403
    assert agent.get(path, headers=write).status_code == 403
    created = agent.post(path, headers=write, json=content)
    assert created.status_code == 201
    revision_id = created.json()['id']
    assert agent.put(path + '/' + identifier, headers=write, json={'name':'X', 'instruction':'Y', 'expected_revision_id':revision_id}).status_code == 422
    full = {'name':'Styl', 'description':'', 'instruction':'ambient', 'enabled':False, 'expected_revision_id':revision_id}
    assert agent.put(path + '/' + identifier, headers=read, json=full).status_code == 403
    updated = agent.put(path + '/' + identifier, headers=write, json=full)
    assert updated.status_code == 200 and set(updated.json()) == {'id', 'style_id', 'sequence'}
    assert agent.get(path + '/' + identifier, headers=read).json()['enabled'] is False
    assert agent.put(path + '/' + identifier, headers=write, json=full).status_code == 409
    assert agent.get(path + '/revisions/' + revision_id, headers=read).json()['enabled'] is True


def test_style_search_filters_latest_revision_before_pagination(tmp_path,monkeypatch):
    from newsrs.agent_audio_api import app as agent_app
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    monkeypatch.setenv('NEWSRS_AGENT_MUSIC_STYLES_TOKEN','5'*43)
    ui=TestClient(app);agent=TestClient(agent_app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234))
    try:
        rows=[]
        for i in range(29):
            response=ui.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':f'Český styl {i:02}','instruction':'ambient','enabled':i%2==0})
            assert response.status_code==201;rows.append(response.json())
        special=ui.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'100%_styl','instruction':'ambient','enabled':False}).json()
        old=rows[0]
        response=ui.put('/api/v1/music/styles/'+old['style_id'],json={'name':'Archivní Český styl','description':'','instruction':'ambient','enabled':False,'expected_revision_id':old['id']})
        assert response.status_code==200
        headers={'Authorization':'Bearer '+'5'*43};params={'q':'ČESKÝ','enabled':'false','limit':5}
        expected=[item for item in rows[1:] if not item['enabled']]
        for target in (ui,agent):
            first=target.get('/api/v1/music/styles',headers=headers,params=params)
            assert first.status_code==200 and len(first.json())==5 and first.json()[0]['name']=='Archivní Český styl'
            assert all(not item['enabled'] and 'český' in item['name'].casefold() for item in first.json())
            second=target.get('/api/v1/music/styles',headers=headers,params={**params,'offset':5,'limit':25}).json()
            assert len(second)==len(expected)+1-5
            assert [item['style_id'] for item in target.get('/api/v1/music/styles',headers=headers,params={'q':'%_','enabled':'false'}).json()]==[special['style_id']]
            assert target.get('/api/v1/music/styles',headers=headers,params={'q':'x'*161}).status_code==422
        assert ui.get('/api/v1/music/styles/'+old['style_id']+'/revisions').json()[1]['id']==old['id']
    finally:agent.close();ui.close()
