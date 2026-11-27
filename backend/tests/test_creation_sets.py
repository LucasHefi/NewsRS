from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from contextlib import nullcontext
from types import SimpleNamespace
import sqlite3

from fastapi.testclient import TestClient

from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.llm_contract import ProviderResult
from test_lyric_generation import setup_generation
import pytest


def test_agent_set_revision_id_recovers_after_lost_response_and_restore(tmp_path, monkeypatch):
    from test_agent_audio_api import auth, client as agent_client
    token = 'S' * 43
    monkeypatch.setenv('NEWSRS_AGENT_CREATION_SETS_WRITE_TOKEN', token)
    data = tmp_path / 'data'; data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data)); upgrade_database(data / 'newsrs.sqlite3')
    local = TestClient(app); agent = agent_client()
    prompt = local.post('/api/v1/prompts', json={'name':'Text', 'instruction':'Text'}).json()
    style = local.post('/api/v1/music/styles', json={'id':str(uuid4()), 'name':'Styl', 'instruction':'Music'}).json()
    identifier, revision_id = str(uuid4()), str(uuid4())
    first = local.post('/api/v1/creation-sets', json={'id':identifier, 'name':'A',
        'prompt_revision_id':prompt['current']['id'], 'style_revision_id':style['id']}).json()
    content = {key:value for key,value in first.items() if key not in {'id','set_id','sequence','created_at'}}
    request = {**content, 'name':'B', 'expected_revision_id':first['id'], 'request_revision_id':revision_id}
    path = '/api/v1/creation-sets/' + identifier
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: agent.put(path, headers=auth(token), json=request), range(2)))
        assert [response.status_code for response in responses] == [200, 200]
        assert responses[0].json() == responses[1].json() == {'id':revision_id, 'set_id':identifier, 'sequence':2}
        assert agent.put(path, headers=auth(token), json={**request, 'name':'other'}).status_code == 409
        assert agent.put(path, headers=auth(token), json={**request, 'expected_revision_id':revision_id}).status_code == 409
        assert agent.put(path, headers=auth(token), json={**request, 'request_revision_id':'not-a-uuid'}).status_code == 422
        later = local.put(path, json={**content, 'name':'C', 'expected_revision_id':revision_id})
        assert later.status_code == 200
        assert local.put('/api/v1/music/styles/' + style['style_id'], json={'name':'Styl', 'description':'',
            'instruction':'Changed', 'enabled':False, 'expected_revision_id':style['id']}).status_code == 200
        assert agent.put(path, headers=auth(token), json=request).json() == responses[0].json()
        assert agent.put(path, headers=auth(token), json={**request, 'request_revision_id':str(uuid4())}).status_code == 409
        archive = tmp_path / 'backup.zip'; create_backup(data, archive)
        restored = tmp_path / 'restored'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert agent.put(path, headers=auth(token), json=request).json() == responses[0].json()
        assert [row['id'] for row in local.get(path + '/revisions').json()] == [later.json()['id'], revision_id, first['id']]
    finally:
        local.close(); agent.close()


def test_set_versions_preview_conflict_and_restore(tmp_path, monkeypatch):
    data = tmp_path/'data'; data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data)); upgrade_database(data/'newsrs.sqlite3')
    client = TestClient(app)
    prompt = client.post('/api/v1/prompts', json={'name':'Text','instruction':'Původní prompt'}).json()
    style = client.post('/api/v1/music/styles', json={'id':str(uuid4()),'name':'Hudba','instruction':'ambient'}).json()
    identifier = str(uuid4())
    content = {'id':identifier,'name':'Sada','description':'Test','prompt_revision_id':prompt['current']['id'],
               'style_revision_id':style['id'],'model':'yue2-3b-q8_0','duration_seconds':90,'steps':16,'seed':7}
    response = client.post('/api/v1/creation-sets', json=content)
    assert response.status_code == 201, response.text
    first = response.json(); assert first['sequence'] == 1
    assert client.post('/api/v1/creation-sets', json=content).status_code == 409
    path = '/api/v1/creation-sets/' + identifier
    preview = client.post(path + '/prepare', json={'expected_revision_id':first['id']})
    assert preview.status_code == 200 and preview.json()['prompt']['instruction'] == 'Původní prompt'
    assert preview.json()['style']['instruction'] == 'ambient' and preview.json()['set']['duration_seconds'] == 90
    changed = {key:value for key,value in first.items() if key not in {'id','set_id','sequence','created_at'}}
    changed.update(name='Druhá', expected_revision_id=first['id'])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.put(path, json=changed), range(2)))
    assert sorted(result.status_code for result in results) == [200,409]
    second = next(result.json() for result in results if result.status_code == 200)
    assert second['sequence'] == 2
    assert client.post(path+'/prepare', json={'expected_revision_id':first['id']}).status_code == 409
    duplicate_id = str(uuid4())
    duplicate = client.post(path+'/duplicate', json={'id':duplicate_id,'name':'Kopie','expected_revision_id':second['id']})
    assert duplicate.status_code == 201 and duplicate.json()['prompt_revision_id'] == first['prompt_revision_id']
    assert client.post('/api/v1/prompts/' + prompt['id'] + '/revisions', json={
        'expected_revision_id':prompt['current']['id'],'instruction':'Nový prompt'}).status_code == 200
    assert client.post(path+'/prepare', json={'expected_revision_id':second['id']}).status_code == 409
    archive = tmp_path/'sets.zip'; create_backup(data, archive)
    restored = tmp_path/'restored'; restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    history = client.get(path+'/revisions').json()
    assert [row['name'] for row in history] == ['Druhá','Sada']
    assert client.get('/api/v1/creation-sets/revisions/' + first['id']).json()['duration_seconds'] == 90


@pytest.mark.parametrize('model', ['yue2-3b-q8_0', 'acestep-v15-turbo'])
def test_set_is_pinned_to_text_and_music_with_overrides(setup_generation, monkeypatch, tmp_path, model):
    client, payload, database, _, prompt = setup_generation
    style = client.post('/api/v1/music/styles', json={'id':str(uuid4()),'name':'Hudba','instruction':'ambient'}).json()
    created = client.post('/api/v1/creation-sets', json={'id':str(uuid4()),'name':'Sada',
        'prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id'],'model':model}).json()
    class Provider:
        async def generate(self, request): return ProviderResult('Sloka', 'model')
    monkeypatch.setattr('newsrs.lyric_generation.make_provider', lambda _: Provider())
    payload.update(creation_set_revision_id=created['id'], style='jednorázový textový styl')
    text = client.post('/api/v1/lyric-generations', json=payload)
    assert text.status_code == 200, text.text
    generation_id = text.json()['id']
    before = client.get('/api/v1/lyric-generations/' + generation_id + '/input').json()
    assert before['creation_set_revision_id'] == created['id']
    lyric = client.get('/api/v1/lyrics').json()[0]
    approved = client.post('/api/v1/lyrics/' + lyric['id'] + '/approval', json={'expected_revision_id':lyric['current']['id']}).json()
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr('newsrs.music_api.license_for_model', lambda *_: True)
    monkeypatch.setattr('newsrs.music_api.runtime_for_model', lambda value: SimpleNamespace(model_id=value))
    monkeypatch.setattr('newsrs.music_api.verified_runtime', lambda _: nullcontext())
    job_data = {'request_key':str(uuid4()),'lyric_document_id':lyric['id'],'lyric_revision_id':approved['current']['id'],
        'creation_set_revision_id':created['id'],'style_revision_id':style['id'],'style':'jednorázová hudba',
        'duration_seconds':10,'steps':8,'seed':99,'model':model}
    job = client.post('/api/v1/music/jobs', json=job_data)
    assert job.status_code == 200, job.text
    job_id = job.json()['job_id']
    input_before = client.get('/api/v1/music/jobs/' + job_id + '/input').json()
    assert (input_before['creation_set_revision_id'], input_before['style'], input_before['seed']) == (created['id'], 'jednorázová hudba', 99)
    change = {key:value for key,value in created.items() if key not in {'id','set_id','sequence','created_at'}}
    change.update(name='Nová sada', expected_revision_id=created['id'])
    assert client.put('/api/v1/creation-sets/' + created['set_id'], json=change).status_code == 200
    assert client.put('/api/v1/music/styles/' + style['style_id'], json={
        'name':'Upravený styl','description':'','instruction':'jiné zadání','enabled':False,
        'expected_revision_id':style['id']}).status_code == 200
    assert client.post('/api/v1/prompts/' + prompt['id'] + '/revisions', json={
        'expected_revision_id':prompt['current']['id'],'instruction':'Jiné pokyny'}).status_code == 200
    assert client.post('/api/v1/lyric-generations', json={**payload,'request_key':str(uuid4())}).status_code == 409
    assert client.post('/api/v1/music/jobs', json={**job_data,'request_key':str(uuid4())}).status_code == 409
    assert client.post('/api/v1/music/jobs', json=job_data).json()['job_id'] == job_id
    assert client.get('/api/v1/music/jobs/' + job_id + '/input').json() == input_before
    assert client.get('/api/v1/lyric-generations/' + generation_id + '/input').json() == before
    archive = tmp_path/'pinned.zip'; create_backup(database.parent, archive)
    restored = tmp_path/'restored-pinned'; restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get('/api/v1/music/jobs/' + job_id + '/input').json() == input_before
    assert client.get('/api/v1/lyric-generations/' + generation_id + '/input').json() == before

    # Restored queued work is interrupted; a user-initiated retry must still
    # deliver the exact original override even after all defaults changed.
    import wave
    from pathlib import Path
    from newsrs import music_supervisor,acestep_worker
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue
    from newsrs.yue_worker import YueRuntime
    calls=[]
    class Completed:
        class Process:
            def poll(self):return 0
        process=Process()
        def wait(self,_timeout):return 0
        def stop(self):pass
    def start(_files,request,directory):
        calls.append(request)
        with wave.open(str(directory/'song.wav'),'wb') as out:
            out.setnchannels(2);out.setsampwidth(2);out.setframerate(48000);out.writeframes(b'\x01\x00\x01\x00'*100)
        return Completed()
    monkeypatch.setattr(music_supervisor,'_gpu_free_mib',lambda:5000)
    if model=='acestep-v15-turbo':
        runtime=acestep_worker.AceRuntime(Path('/synthetic-ace'))
        monkeypatch.setattr(acestep_worker,'verified_files',lambda _:nullcontext({}))
        monkeypatch.setattr(acestep_worker,'verify_unchanged',lambda _:None)
        monkeypatch.setattr(acestep_worker,'start_verified',start)
    else:
        runtime=YueRuntime(Path('/synthetic'),Path('/synthetic'),Path('/synthetic'),{})
        monkeypatch.setattr(music_supervisor,'verified_files',lambda _:nullcontext({}))
        monkeypatch.setattr(music_supervisor,'verify_unchanged',lambda _:None)
        monkeypatch.setattr(music_supervisor,'start_verified',start)
    retried=client.post('/api/v1/music/jobs/'+job_id+'/retry',json={'request_key':str(uuid4())})
    assert retried.status_code==200,retried.text
    retry_id=retried.json()['job_id'];engine=create_sqlite_engine(restored/'newsrs.sqlite3')
    try:
        result=music_supervisor.run_one(JobQueue(engine),runtime,restored)
        assert result.status=='succeeded' and result.job_id==retry_id and len(calls)==1
        request=calls[0]
        assert (request.lyrics,request.style,request.duration_seconds,request.steps,request.seed)==(
            input_before['lyric_body'],input_before['style'],input_before['duration_seconds'],input_before['steps'],input_before['seed'])
        retry_input=client.get('/api/v1/music/jobs/'+retry_id+'/input').json()
        assert (retry_input['creation_set_revision_id'],retry_input['style_revision_id'])==(created['id'],style['id'])
    finally:engine.dispose()


def test_agent_set_scopes_and_preview_are_separate(tmp_path, monkeypatch):
    from newsrs.agent_audio_api import app as agent_app
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path)); upgrade_database(tmp_path/'newsrs.sqlite3')
    ordinary = TestClient(app)
    prompt = ordinary.post('/api/v1/prompts', json={'name':'P','instruction':'private prompt'}).json()
    style = ordinary.post('/api/v1/music/styles', json={'id':str(uuid4()),'name':'S','instruction':'private style'}).json()
    for scope, token in [('CREATION_SETS','5'),('CREATION_SETS_WRITE','6'),('CREATION_SETS_PREVIEW','7')]:
        monkeypatch.setenv('NEWSRS_AGENT_' + scope + '_TOKEN', token * 43)
    agent = TestClient(agent_app, base_url='http://127.0.0.1:18766', client=('127.0.0.1',1234))
    headers = lambda value: {'Authorization':'Bearer ' + value * 43}
    identifier = str(uuid4()); url = '/api/v1/creation-sets'
    data = {'id':identifier,'name':'Set','prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id']}
    assert agent.post(url, headers=headers('5'), json=data).status_code == 403
    created = agent.post(url, headers=headers('6'), json=data)
    assert created.status_code == 201 and set(created.json()) == {'id','set_id','sequence'}
    assert agent.get(url, headers=headers('6')).status_code == 403
    path = url + '/' + identifier + '/prepare'; request = {'expected_revision_id':created.json()['id']}
    assert agent.post(path, headers=headers('5'), json=request).status_code == 403
    preview = agent.post(path, headers=headers('7'), json=request)
    assert preview.status_code == 200 and preview.json()['prompt']['instruction'] == 'private prompt'


def test_old_0052_backup_gains_empty_sets_and_keeps_styles(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path)); database = tmp_path/'newsrs.sqlite3'; upgrade_database(database)
    client = TestClient(app)
    style = client.post('/api/v1/music/styles', json={'id':str(uuid4()), 'name':'Styl', 'instruction':'ambient'}).json()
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
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0052_obs_metrics'")
    archive = tmp_path/'old.zip'; create_backup(tmp_path, archive, source_schema='0052_obs_metrics')
    restored = tmp_path/'restored'; restore_backup(archive, restored)
    with sqlite3.connect(restored/'newsrs.sqlite3') as db:
        assert db.execute('SELECT instruction FROM music_style_revisions WHERE id=?', (style['id'],)).fetchone() == ('ambient',)
        assert db.execute('SELECT count(*) FROM creation_sets').fetchone() == (0,)
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []


def test_prepared_set_old_prompt_is_rejected_at_generation(setup_generation):
    client,payload,_,_,prompt=setup_generation
    style=client.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'Styl','instruction':'ambient'}).json()
    created=client.post('/api/v1/creation-sets',json={'id':str(uuid4()),'name':'Sada',
        'prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id'],'model':'yue2-3b-q8_0'}).json()
    assert client.post('/api/v1/creation-sets/'+created['set_id']+'/prepare',json={'expected_revision_id':created['id']}).status_code==200
    updated=client.post('/api/v1/prompts/'+prompt['id']+'/revisions',json={'expected_revision_id':prompt['current']['id'],'instruction':'Změněný pokyn'})
    assert updated.status_code==200
    response=client.post('/api/v1/lyric-generations',json={**payload,'creation_set_revision_id':created['id']})
    assert response.status_code==409 and 'Prompt nebo hudební styl sady' in response.text


def test_set_search_filters_latest_revision_before_pagination(tmp_path,monkeypatch):
    from newsrs.agent_audio_api import app as agent_app
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    monkeypatch.setenv('NEWSRS_AGENT_CREATION_SETS_TOKEN','5'*43)
    ui=TestClient(app);agent=TestClient(agent_app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234))
    prompt=ui.post('/api/v1/prompts',json={'name':'P','instruction':'Pokyn'}).json()
    style=ui.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'S','instruction':'Styl'}).json()
    base={'prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id']}
    try:
        rows=[]
        for i in range(29):
            response=ui.post('/api/v1/creation-sets',json={**base,'id':str(uuid4()),'name':f'Česko {i:02}','enabled':i%2==0})
            assert response.status_code==201;rows.append(response.json())
        special=ui.post('/api/v1/creation-sets',json={**base,'id':str(uuid4()),'name':'100%_test','enabled':False}).json()
        changed=rows[0];body={key:value for key,value in changed.items() if key not in {'id','set_id','sequence','created_at'}}
        body.update(expected_revision_id=changed['id'],enabled=False,name='Archivní Česko')
        assert ui.put('/api/v1/creation-sets/'+changed['set_id'],json=body).status_code==200
        headers={'Authorization':'Bearer '+'5'*43};params={'q':'ČESKO','enabled':'false','limit':5}
        expected=[item for item in rows[1:] if not item['enabled']]
        for target in (ui,agent):
            response=target.get('/api/v1/creation-sets',headers=headers,params=params)
            assert response.status_code==200 and len(response.json())==5
            assert response.json()[0]['name']=='Archivní Česko'
            assert all(not item['enabled'] and 'česko' in item['name'].casefold() for item in response.json())
            assert target.get('/api/v1/creation-sets',headers=headers,params={**params,'offset':5,'limit':25}).status_code==200
            second=target.get('/api/v1/creation-sets',headers=headers,params={**params,'offset':5,'limit':25}).json()
            assert len(second)==len(expected)+1-5
            assert [item['set_id'] for item in target.get('/api/v1/creation-sets',headers=headers,params={'q':'%_','enabled':'false'}).json()]==[special['set_id']]
            assert target.get('/api/v1/creation-sets',headers=headers,params={'q':'x'*161}).status_code==422
        assert ui.post('/api/v1/creation-sets/'+changed['set_id']+'/prepare',json={'expected_revision_id':changed['id']}).status_code==409
        assert ui.get('/api/v1/creation-sets/'+changed['set_id']+'/revisions').json()[1]['id']==changed['id']
    finally:agent.close();ui.close()


def test_set_prompt_can_be_overridden_for_one_text_job_without_losing_origin(setup_generation,monkeypatch):
    client,payload,_,_,original=setup_generation
    style=client.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'Styl','instruction':'ambient'}).json()
    created=client.post('/api/v1/creation-sets',json={'id':str(uuid4()),'name':'Sada',
        'prompt_revision_id':original['current']['id'],'style_revision_id':style['id'],'model':'yue2-3b-q8_0'}).json()
    alternative=client.post('/api/v1/prompts',json={'name':'Jiný prompt','instruction':'Jednorázové jiné zadání.'}).json()
    calls=[]
    class Provider:
        async def generate(self,request):
            calls.append(request);return ProviderResult('Sloka','syntetický model')
    monkeypatch.setattr('newsrs.lyric_generation.make_provider',lambda _:Provider())
    submitted={**payload,'creation_set_revision_id':created['id'],'prompt_id':alternative['id'],
               'prompt_revision_id':alternative['current']['id']}
    result=client.post('/api/v1/lyric-generations',json=submitted)
    assert result.status_code==200 and result.json()['status']=='completed'
    used=client.get('/api/v1/lyric-generations/'+result.json()['id']+'/input').json()
    assert used['creation_set_revision_id']==created['id'] and used['prompt_revision_id']==alternative['current']['id']
    assert 'Jednorázové jiné zadání.' in used['system_instruction']
    assert calls[0].input.system_instruction==used['system_instruction']
    assert client.get('/api/v1/creation-sets/'+created['set_id']).json()['prompt_revision_id']==original['current']['id']
