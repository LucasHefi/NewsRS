from previous_schema import remove_feed_assignment_schema

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta
import sqlite3
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs import backup_bundle
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobConflict, JobQueue
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import GenerationJob, GenerationJobEvent, utc_now
from test_job_queue import fixture_queue


def interrupted_fixture(tmp_path, monkeypatch):
    database, engine, queue, original, client, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    spec = replace(original, engine='yue2', model='yue2-3b-q8_0', duration_seconds=10,
                   max_attempts=1, style='melodický pop', steps=8)
    original_job, _ = queue.enqueue(str(uuid4()), spec)
    lease = queue.claim(lease_seconds=5)
    assert lease and lease.job.id == original_job.id
    assert JobQueue(engine, clock=lambda: utc_now() + timedelta(seconds=6)).recover_expired() == 1
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr('newsrs.music_api.license_acknowledged', lambda _session: True)
    monkeypatch.setattr('newsrs.music_api.selected_runtime', lambda: SimpleNamespace(model_id='yue2-3b-q8_0'))
    monkeypatch.setattr('newsrs.music_api.verified_files', lambda _runtime: nullcontext({}))
    return database, engine, queue, spec, client, article, original_job


def test_retry_preserves_provenance_and_is_idempotent(tmp_path, monkeypatch):
    _, engine, queue, spec, client, _, parent = interrupted_fixture(tmp_path, monkeypatch)
    try:
        key = str(uuid4())
        url = f'/api/v1/music/jobs/{parent.id}/retry'
        response = client.post(url, json={'request_key': key})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['created'] and result['status'] == 'queued' and not result['worker_started']
        child = queue.get(result['job_id'])
        assert child.id != parent.id and child.retry_of_job_id == parent.id
        parent_input=client.get(f'/api/v1/music/jobs/{parent.id}/input').json()
        child_input=client.get(f'/api/v1/music/jobs/{child.id}/input').json()
        assert {k:v for k,v in parent_input.items() if k!='job_id'} == {k:v for k,v in child_input.items() if k!='job_id'}
        assert (child.lyric_revision_id, child.style, child.seed, child.steps, child.duration_seconds) == (
            spec.lyric_revision_id, spec.style, spec.seed, spec.steps, spec.duration_seconds)
        assert queue.get(parent.id).status == 'interrupted'
        repeated = client.post(url, json={'request_key': key}).json()
        assert not repeated['created'] and repeated['job_id'] == child.id
        assert client.post(url, json={'request_key': str(uuid4())}).status_code == 409
        listing = {job['id']: job for job in client.get('/api/v1/music/jobs').json()}
        assert listing[parent.id]['retry_job_id'] == child.id
        assert listing[child.id]['retry_of_job_id'] == parent.id
        lookup = client.get(f'/api/v1/music/jobs/by-request/{key}').json()
        assert lookup['retry_of_job_id'] == parent.id
        with Session(engine) as session:
            original_key = session.get(GenerationJob, parent.id).idempotency_key
            events = list(session.scalars(select(GenerationJobEvent.event).where(GenerationJobEvent.job_id == child.id)))
            assert events == ['queued']
            session.execute(delete(GenerationJobEvent).where(GenerationJobEvent.job_id == parent.id))
            session.delete(session.get(GenerationJob, parent.id))
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
        assert client.post(url, json={'request_key': original_key}).status_code == 409
    finally:
        engine.dispose()


def test_concurrent_distinct_retry_requests_create_only_one_child(tmp_path, monkeypatch):
    _, engine, _, _, _, _, parent = interrupted_fixture(tmp_path, monkeypatch)
    try:
        def submit(_):
            return TestClient(app).post(f'/api/v1/music/jobs/{parent.id}/retry', json={'request_key': str(uuid4())})
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(submit, range(2)))
        assert sorted(response.status_code for response in responses) == [200, 409]
        with Session(engine) as session:
            assert len(list(session.scalars(select(GenerationJob).where(GenerationJob.retry_of_job_id == parent.id)))) == 1
    finally:
        engine.dispose()


def test_retry_checks_current_approval_runtime_and_parent_status(tmp_path, monkeypatch):
    _, engine, queue, spec, client, article, parent = interrupted_fixture(tmp_path, monkeypatch)
    try:
        url = f'/api/v1/music/jobs/{parent.id}/retry'
        assert client.post('/api/v1/music/jobs/not-found/retry', json={'request_key': str(uuid4())}).status_code == 404
        queued, _ = queue.enqueue(str(uuid4()), spec)
        assert client.post(f'/api/v1/music/jobs/{queued.id}/retry', json={'request_key': str(uuid4())}).status_code == 409
        monkeypatch.setattr('newsrs.music_api.selected_runtime', lambda: None)
        assert client.post(url, json={'request_key': str(uuid4())}).status_code == 409
        monkeypatch.setattr('newsrs.music_api.selected_runtime', lambda: SimpleNamespace(model_id='yue2-3b-q8_0'))
        assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'rejected'}).status_code == 200
        assert client.post(url, json={'request_key': str(uuid4())}).status_code == 409
        with Session(engine) as session:
            assert session.scalar(select(GenerationJob.id).where(GenerationJob.retry_of_job_id == parent.id)) is None
    finally:
        engine.dispose()


def test_queue_rejects_changed_retry_parameters(tmp_path, monkeypatch):
    _, engine, queue, spec, _, _, parent = interrupted_fixture(tmp_path, monkeypatch)
    try:
        with pytest.raises(JobConflict, match='neodpovídá'):
            queue.enqueue(str(uuid4()), replace(spec, retry_of_job_id=parent.id, seed=spec.seed + 1))
        assert queue.get(parent.id).status == 'interrupted'
    finally:
        engine.dispose()


def test_failed_job_can_be_retried_without_rewriting_failure(tmp_path, monkeypatch):
    _, engine, queue, spec, client, _, _ = interrupted_fixture(tmp_path, monkeypatch)
    try:
        failed, _ = queue.enqueue(str(uuid4()), spec)
        lease = queue.claim()
        assert lease.job.id == failed.id
        queue.fail(failed.id, lease.token, 'worker_error')
        response = client.post(f'/api/v1/music/jobs/{failed.id}/retry', json={'request_key': str(uuid4())})
        assert response.status_code == 200
        assert queue.get(response.json()['job_id']).retry_of_job_id == failed.id
        assert queue.get(failed.id).failure_code == 'worker_error'
    finally:
        engine.dispose()


def test_retry_link_survives_backup_and_restored_work_does_not_start(tmp_path, monkeypatch):
    _, engine, queue, _, client, _, parent = interrupted_fixture(tmp_path, monkeypatch)
    try:
        result = client.post(f'/api/v1/music/jobs/{parent.id}/retry', json={'request_key': str(uuid4())}).json()
        archive = tmp_path / 'retry.zip'
        backup_bundle.create_backup(tmp_path, archive)
        restored = tmp_path / 'restore'
        backup_bundle.restore_backup(archive, restored)
        restored_engine = create_sqlite_engine(restored / 'newsrs.sqlite3')
        try:
            child = JobQueue(restored_engine).get(result['job_id'])
            assert child.retry_of_job_id == parent.id and child.status == 'interrupted'
            assert JobQueue(restored_engine).claim() is None
            assert queue.get(child.id).status == 'queued'
        finally:
            restored_engine.dispose()
    finally:
        engine.dispose()


def test_0024_backup_and_database_upgrade_without_inventing_retry(tmp_path, monkeypatch):
    path, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    parent, _ = queue.enqueue(str(uuid4()), spec)
    engine.dispose()
    with sqlite3.connect(path) as database:
        remove_feed_assignment_schema(database)
        database.execute('DROP INDEX uq_generation_jobs_retry_of')
        database.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        database.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');database.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');database.execute('DROP TABLE IF EXISTS song_wizard_runs');database.execute('DROP TABLE IF EXISTS local_lyric_receipts');database.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');database.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');database.execute('DROP TABLE IF EXISTS agent_backup_uploads');database.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');database.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');database.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');database.execute("UPDATE alembic_version SET version_num='0024_feed_conflict_records'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0024_feed_conflict_records')
    archive = tmp_path / 'old24.zip'
    backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, restored)
    upgrade_database(path)
    for database_path in (path, restored / 'newsrs.sqlite3'):
        with sqlite3.connect(database_path) as database:
            assert 'retry_of_job_id' in {row[1] for row in database.execute('PRAGMA table_info(generation_jobs)')}
            assert database.execute('SELECT retry_of_job_id FROM generation_jobs WHERE id=?', (parent.id,)).fetchone() == (None,)
            assert database.execute('PRAGMA foreign_key_check').fetchall() == []
            assert database.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)


def test_interrupted_job_input_retains_lyric_and_flags_changed_sources(tmp_path, monkeypatch):
    _, engine, queue, spec, client, article, parent = interrupted_fixture(tmp_path, monkeypatch)
    try:
        url=f'/api/v1/music/jobs/{parent.id}/input'
        response=client.get(url)
        assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
        original=response.json()
        assert original['job_id']==parent.id and original['lyric_revision_id']==spec.lyric_revision_id
        assert original['style']=='melodický pop' and original['seed']==spec.seed
        assert original['duration_seconds']==10 and original['steps']==8 and original['lyric_current'] and original['sources_current']
        lyrics=client.get('/api/v1/lyrics').json()
        lyric=next(item for item in lyrics if item['current']['id']==spec.lyric_revision_id)
        assert original['lyric_title']==lyric['current']['title'] and original['lyric_body']==lyric['current']['body']
        changed=client.post(f"/api/v1/lyrics/{lyric['id']}/revisions",json={'expected_revision_id':spec.lyric_revision_id,
            'title':'Pozdější text','body':'Zcela jiné znění'})
        assert changed.status_code==200
        assert client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'rejected'}).status_code==200
        stale=client.get(url).json()
        assert not stale['lyric_current'] and not stale['sources_current']
        assert stale['lyric_title']==original['lyric_title'] and stale['lyric_body']==original['lyric_body']
        assert client.post(f'/api/v1/music/jobs/{parent.id}/retry',json={'request_key':str(uuid4())}).status_code==409
        assert client.get(f'/api/v1/music/jobs/{uuid4()}/input').status_code==404
    finally:
        engine.dispose()
