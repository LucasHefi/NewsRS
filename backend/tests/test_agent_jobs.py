from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.job_queue import JobConflict, JobSpec
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue

READ = 'j' * 43
WRITE = 'w' * 43
CANCEL = 'c' * 43
OTHER = 'x' * 43


def setup(tmp_path, monkeypatch):
    path, engine, queue, spec, ordinary, feed, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_WRITE_TOKEN', WRITE)
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_CANCEL_TOKEN', CANCEL)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr('newsrs.music_api.license_for_model', lambda session, model: True)
    monkeypatch.setattr('newsrs.music_api.runtime_for_model', lambda model: SimpleNamespace(model_id=model))
    monkeypatch.setattr('newsrs.music_api.verified_runtime', lambda runtime: nullcontext())
    data = {'request_key':str(uuid4()), 'lyric_document_id':lyric['id'], 'lyric_revision_id':lyric['current']['id'],
            'model':'yue2-3b-q8_0','duration_seconds':10,'steps':8,'seed':42,'style':'test'}
    return path, engine, queue, ordinary, client(), data, article


def test_agent_job_filters_apply_before_pagination_and_include_old_lyric_revisions(tmp_path, monkeypatch):
    _, engine, queue, ordinary, api, data, article = setup(tmp_path, monkeypatch)
    try:
        spec = JobSpec(data['lyric_revision_id'], 'yue2', 'yue2-3b-q8_0', 10, 42)
        old, _ = queue.enqueue('older-queued', spec)
        for index in range(30):
            newer, _ = queue.enqueue(f'newer-cancelled-{index}', spec)
            queue.cancel(newer.id)
        other = ordinary.post('/api/v1/lyrics', json={'article_id':article['id'],
            'article_revision_id':article['current_revision_id'], 'title':'Jiný text', 'body':'Sloka'}).json()
        other = ordinary.post(f"/api/v1/lyrics/{other['id']}/approval", json={'expected_revision_id':other['current']['id']}).json()
        other_spec = JobSpec(other['current']['id'], 'yue2', 'yue2-3b-q8_0', 10, 42)
        different, _ = queue.enqueue('different-lyric', other_spec)
        edited = ordinary.post(f"/api/v1/lyrics/{data['lyric_document_id']}/revisions", json={
            'expected_revision_id':data['lyric_revision_id'], 'title':'Nové znění', 'body':'Jiná sloka'})
        assert edited.status_code == 200
        params = {'status':'queued','lyric_document_id':data['lyric_document_id'],'limit':1}
        response = api.get('/api/v1/jobs', headers=auth(READ), params=params)
        assert response.status_code == 200 and [job['id'] for job in response.json()] == [old.id]
        assert api.get('/api/v1/jobs', headers=auth(READ), params={**params,'offset':1}).json() == []
        assert [job['id'] for job in api.get('/api/v1/jobs', headers=auth(READ), params={'status':'queued','lyric_document_id':other['id']}).json()] == [different.id]
        assert ordinary.get('/api/v1/music/jobs', params=params).json()[0]['id'] == old.id
        assert api.get('/api/v1/jobs', headers=auth(READ), params={'status':'invalid'}).status_code == 422
        assert api.get('/api/v1/jobs', headers=auth(READ), params={'lyric_document_id':'invalid'}).status_code == 422
        assert api.get('/api/v1/jobs', headers=auth(WRITE), params=params).status_code == 403
    finally:
        engine.dispose()


def test_agent_queue_scopes_replay_context_and_cancel(tmp_path, monkeypatch):
    path, engine, queue, ordinary, api, data, _ = setup(tmp_path, monkeypatch)
    url = '/api/v1/jobs'
    assert api.post(url, headers=auth(READ), json=data).status_code == 403
    assert api.post(url, headers=auth(CANCEL), json=data).status_code == 403
    assert api.post(url, json=data).status_code == 401
    assert api.post(url, headers=auth(OTHER), json=data).status_code == 401
    assert api.post(url, headers={**auth(WRITE),'Origin':'http://localhost'}, json=data).status_code == 403
    assert client('192.0.2.1').post(url, headers=auth(WRITE), json=data).status_code == 403
    bad = api.post(url, headers=auth(WRITE), json={**data,'extra':WRITE})
    assert bad.status_code == 422 and WRITE not in bad.text
    assert api.post(url, headers=auth(WRITE), json={**data,'steps':True}).status_code == 422
    created = api.post(url, headers=auth(WRITE), json=data)
    assert created.status_code == 200 and created.headers['cache-control'] == 'private, no-store'
    result = created.json(); job_id = result['job_id']
    assert result == {'job_id':job_id,'status':'queued','created':True,'worker_started':False,'worker_mode':'external'}
    assert not api.post(url, headers=auth(WRITE), json=data).json()['created']
    assert api.post(url, headers=auth(WRITE), json={**data,'seed':43}).status_code == 409
    assert api.get(f'{url}/{job_id}', headers=auth(WRITE)).status_code == 403
    assert api.get(f'{url}/{job_id}', headers=auth(READ)).json()['queue_origin'] == 'agent'
    assert ordinary.get(f"/api/v1/music/jobs/by-request/{data['request_key']}").json()['queue_origin'] == 'agent'
    lookup=f"{url}/by-request/{data['request_key']}"
    assert api.get(lookup,headers=auth(WRITE)).status_code==403
    found=api.get(lookup,headers=auth(READ));assert found.status_code==200 and found.headers['cache-control']=='private, no-store'
    assert found.json()['request_key']==data['request_key'] and found.json()['job']['id']==job_id
    assert api.get(f'{url}/by-request/{uuid4()}',headers=auth(READ)).status_code==404
    assert api.get(f'{url}/by-request/not-a-uuid',headers=auth(READ)).status_code==422
    assert any(e['action']=='agent_queued' for e in ordinary.get('/api/v1/activity?category=music').json()['events'])
    context_url = f'{url}/{job_id}/control-context'; cancel_url = f'{url}/{job_id}/cancel'
    context = api.get(context_url, headers=auth(READ)).json()
    assert context == {'job_id':job_id,'status':'queued','sequence':1}
    request = {'expected_status':'queued','expected_sequence':1}
    assert api.post(cancel_url, headers=auth(WRITE), json=request).status_code == 403
    assert api.post(cancel_url, headers=auth(READ), json=request).status_code == 403
    cancelled = api.post(cancel_url, headers=auth(CANCEL), json=request).json()
    assert cancelled == {'job_id':job_id,'status':'cancelled','sequence':2,'changed':True}
    event_url = f'{url}/{job_id}/events/2'
    assert api.get(event_url, headers=auth(READ)).json() == {'job_id':job_id,'sequence':2,'event':'cancelled','agent_origin':True}
    assert api.get(event_url, headers=auth(CANCEL)).status_code == 403
    assert api.get(f'{url}/{job_id}/events/3', headers=auth(READ)).status_code == 404
    assert api.get(f'{url}/{job_id}/events/0', headers=auth(READ)).status_code == 422
    assert api.post(cancel_url, headers=auth(CANCEL), json=request).status_code == 409
    repeated = api.post(cancel_url, headers=auth(CANCEL), json={'expected_status':'cancelled','expected_sequence':2}).json()
    assert repeated == {'job_id':job_id,'status':'cancelled','sequence':2,'changed':False}
    replay = api.post(url, headers=auth(WRITE), json=data).json()
    assert not replay['created'] and replay['status']=='cancelled' and not replay['worker_started']
    assert any(e['action']=='agent_cancelled' for e in ordinary.get('/api/v1/activity?category=music').json()['events'])
    archive = tmp_path/'jobs.zip'; create_backup(tmp_path,archive)
    target = tmp_path/'restored'; restore_backup(archive,target)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(target))
    assert api.get(f'{url}/{job_id}',headers=auth(READ)).json()['queue_origin']=='agent'
    assert api.get(lookup,headers=auth(READ)).json()['job']['status']=='cancelled'
    assert api.get(event_url,headers=auth(READ)).json()['agent_origin'] is True
    assert any(e['action']=='agent_cancelled' for e in ordinary.get('/api/v1/activity?category=music').json()['events'])
    engine.dispose()


def test_agent_running_job_requires_current_context_and_records_request(tmp_path, monkeypatch):
    _, engine, queue, ordinary, api, data, _ = setup(tmp_path, monkeypatch)
    result = api.post('/api/v1/jobs', headers=auth(WRITE), json=data).json(); job_id=result['job_id']
    lease = queue.claim(); assert lease.job.id == job_id
    url=f'/api/v1/jobs/{job_id}'
    assert api.post(url+'/cancel', headers=auth(CANCEL), json={'expected_status':'queued','expected_sequence':1}).status_code == 409
    context=api.get(url+'/control-context',headers=auth(READ)).json()
    assert context == {'job_id':job_id,'status':'running','sequence':2}
    result=api.post(url+'/cancel',headers=auth(CANCEL),json={'expected_status':'running','expected_sequence':2}).json()
    assert result == {'job_id':job_id,'status':'cancel_requested','sequence':3,'changed':True}
    assert any(e['action']=='agent_cancel_requested' for e in ordinary.get('/api/v1/activity?category=music').json()['events'])
    assert queue.acknowledge_cancel(job_id, lease.token).status == 'cancelled'
    assert api.get(url+'/events/4', headers=auth(READ)).json() == {'job_id':job_id,'sequence':4,'event':'cancelled','agent_origin':False}
    assert api.get(url+'/control-context',headers=auth(READ)).json()['sequence'] == 4
    events=ordinary.get('/api/v1/activity?category=music').json()['events']
    assert any(e['action']=='cancelled' and e['sequence']==4 for e in events)
    engine.dispose()


def test_agent_queue_races_source_checks_and_rollback(tmp_path, monkeypatch):
    path, engine, queue, ordinary, api, data, article = setup(tmp_path, monkeypatch)
    def create(_): return api.post('/api/v1/jobs',headers=auth(WRITE),json=data)
    with ThreadPoolExecutor(max_workers=2) as pool: responses=list(pool.map(create,range(2)))
    assert all(r.status_code==200 for r in responses)
    assert sorted(r.json()['created'] for r in responses)==[False,True]
    job_id=responses[0].json()['job_id']; assert len({r.json()['job_id'] for r in responses})==1
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER fail_agent_job BEFORE INSERT ON generation_job_agent_events BEGIN SELECT RAISE(ABORT,'fail'); END")
    failing=TestClient(api.app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
    assert failing.post('/api/v1/jobs',headers=auth(WRITE),json={**data,'request_key':str(uuid4())}).status_code==500
    assert failing.post(f'/api/v1/jobs/{job_id}/cancel',headers=auth(CANCEL),json={'expected_status':'queued','expected_sequence':1}).status_code==500
    assert queue.get(job_id).status=='queued'
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT count(*) FROM generation_jobs').fetchone()[0]==1
        db.execute('DROP TRIGGER fail_agent_job')
    assert ordinary.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'rejected'}).status_code==200
    assert api.post('/api/v1/jobs',headers=auth(WRITE),json={**data,'request_key':str(uuid4())}).status_code==409
    assert not api.post('/api/v1/jobs',headers=auth(WRITE),json=data).json()['created']
    engine.dispose()


def test_agent_does_not_claim_existing_non_agent_request(tmp_path, monkeypatch):
    _, engine, queue, ordinary, api, data, _ = setup(tmp_path, monkeypatch)
    local = ordinary.post('/api/v1/music/jobs', json=data)
    assert local.status_code==200 and local.json()['created']
    assert api.post('/api/v1/jobs',headers=auth(WRITE),json=data).status_code==409
    assert ordinary.get(f"/api/v1/music/jobs/by-request/{data['request_key']}").json()['queue_origin']=='unknown'
    engine.dispose()


def test_agent_requires_license_runtime_and_supported_job(tmp_path, monkeypatch):
    _, engine, queue, ordinary, api, data, _ = setup(tmp_path, monkeypatch)
    monkeypatch.setattr('newsrs.music_api.license_for_model', lambda session, model: False)
    assert api.post('/api/v1/jobs', headers=auth(WRITE), json=data).status_code == 409
    monkeypatch.setattr('newsrs.music_api.license_for_model', lambda session, model: True)
    monkeypatch.setattr('newsrs.music_api.runtime_for_model', lambda model: None)
    assert api.post('/api/v1/jobs', headers=auth(WRITE), json=data).status_code == 409
    unsupported, _ = queue.enqueue('unsupported-model', JobSpec(data['lyric_revision_id'],'yue2','test-model',10,42))
    url=f'/api/v1/jobs/{unsupported.id}'
    assert api.get(url+'/control-context', headers=auth(READ)).status_code == 404
    assert api.get(url+'/events/1', headers=auth(READ)).status_code == 404
    assert api.post(url+'/cancel', headers=auth(CANCEL), json={'expected_status':'queued','expected_sequence':1}).status_code == 404
    assert queue.get(unsupported.id).status == 'queued'
    monkeypatch.setenv('NEWSRS_AGENT_JOBS_CANCEL_TOKEN', WRITE)
    assert api.post('/api/v1/jobs', headers=auth(WRITE), json=data).status_code == 503
    monkeypatch.delenv('NEWSRS_AGENT_JOBS_WRITE_TOKEN')
    assert api.post('/api/v1/jobs', headers=auth(WRITE), json=data).status_code == 503
    engine.dispose()


def test_agent_local_mode_starts_worker_only_for_new_job(tmp_path, monkeypatch):
    _, engine, queue, ordinary, api, data, _ = setup(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'local')
    launches=[]
    monkeypatch.setattr('newsrs.music_api.launch_worker', lambda: launches.append(True))
    created=api.post('/api/v1/jobs',headers=auth(WRITE),json=data).json()
    replay=api.post('/api/v1/jobs',headers=auth(WRITE),json=data).json()
    assert created['created'] and created['worker_mode']=='local' and created['worker_started']
    assert not replay['created'] and not replay['worker_started'] and len(launches)==1
    def fail_launch(): raise OSError('failure')
    monkeypatch.setattr('newsrs.music_api.launch_worker',fail_launch)
    pending=api.post('/api/v1/jobs',headers=auth(WRITE),json={**data,'request_key':str(uuid4())}).json()
    assert pending['created'] and not pending['worker_started'] and queue.get(pending['job_id']).status=='queued'
    engine.dispose()


def test_agent_job_migration_and_backup_provenance(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from newsrs import migrate
    path, engine, queue, ordinary, api, data, _ = setup(tmp_path, monkeypatch)
    config=Config(); config.set_main_option('script_location',str(Path(migrate.__file__).parent/'migrations'))
    def downgrade():
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE');config.attributes['connection']=connection
            command.downgrade(config,'0045_agent_lyrics')
    try:
        downgrade()
        archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0045_agent_lyrics')
        restore_backup(archive,tmp_path/'old-restored')
        migrate.upgrade_database(path)
        job_id=api.post('/api/v1/jobs',headers=auth(WRITE),json=data).json()['job_id']
        with pytest.raises(RuntimeError,match='provenance'):downgrade()
        with sqlite3.connect(path) as db:
            event=db.execute('SELECT event_id FROM generation_job_agent_events').fetchone()[0]
            db.execute("UPDATE generation_job_events SET event='started' WHERE id=?",(event,))
        with pytest.raises(BackupError,match='Původ události'):create_backup(tmp_path,tmp_path/'invalid.zip')
        assert job_id
    finally:engine.dispose()


def test_agent_retry_is_scoped_fenced_idempotent_and_preserves_input(tmp_path, monkeypatch):
    _, engine, queue, ordinary, api, data, article = setup(tmp_path, monkeypatch)
    try:
        parent = api.post('/api/v1/jobs', headers=auth(WRITE), json=data).json()['job_id']
        lease = queue.claim(); queue.fail(parent, lease.token, 'worker_error')
        context = api.get(f'/api/v1/jobs/{parent}/control-context', headers=auth(READ)).json()
        assert context['status'] == 'failed'
        retry_spec = JobSpec(data['lyric_revision_id'], 'yue2', data['model'], 10, 42, style='test', steps=8, retry_of_job_id=parent)
        with pytest.raises(JobConflict, match='Stav úlohy se změnil'):
            queue.enqueue(str(uuid4()), retry_spec, agent=True, expected_parent=('failed', context['sequence'] - 1))
        payload = {'request_key':str(uuid4()), 'expected_status':'failed', 'expected_sequence':context['sequence']}
        endpoint = f'/api/v1/jobs/{parent}/retry'
        assert api.post(endpoint, headers=auth(READ), json=payload).status_code == 403
        assert api.post(endpoint, headers=auth(CANCEL), json=payload).status_code == 403
        assert api.post(endpoint, headers=auth(WRITE), json={**payload,'expected_sequence':1}).status_code == 409
        assert api.post(endpoint, headers=auth(WRITE), json={**payload,'expected_sequence':True}).status_code == 422
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: api.post(endpoint, headers=auth(WRITE), json=payload), range(2)))
        assert all(r.status_code == 200 for r in responses)
        assert sorted(r.json()['created'] for r in responses) == [False, True]
        child = responses[0].json()['job_id']
        assert all(r.json()['job_id'] == child for r in responses)
        assert api.post(endpoint, headers=auth(WRITE), json={**payload,'request_key':str(uuid4())}).status_code == 409
        jobs = {j['id']: j for j in api.get('/api/v1/jobs', headers=auth(READ)).json()}
        assert len(jobs) == 2 and jobs[parent]['retry_job_id'] == child
        assert jobs[child]['retry_of_job_id'] == parent and jobs[child]['queue_origin'] == 'agent'
        original = ordinary.get(f'/api/v1/music/jobs/{parent}/input').json()
        repeated = ordinary.get(f'/api/v1/music/jobs/{child}/input').json()
        for key in ('lyric_revision_id','style','seed','duration_seconds','steps','model','prevent_early_end'):
            assert repeated[key] == original[key]
        # A newly failed job cannot be retried after its source is revoked.
        queue.cancel(child)
        second = api.post('/api/v1/jobs', headers=auth(WRITE), json={**data,'request_key':str(uuid4())}).json()['job_id']
        lease = queue.claim(); queue.fail(second, lease.token, 'worker_error')
        second_context = api.get(f'/api/v1/jobs/{second}/control-context', headers=auth(READ)).json()
        assert ordinary.post(f"/api/v1/articles/{article['id']}/decision", json={'decision':'rejected'}).status_code == 200
        rejected = api.post(f'/api/v1/jobs/{second}/retry', headers=auth(WRITE), json={
            'request_key':str(uuid4()), 'expected_status':'failed', 'expected_sequence':second_context['sequence']})
        assert rejected.status_code == 409
    finally:
        engine.dispose()
