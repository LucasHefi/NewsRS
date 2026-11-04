"""Preserve and execute the optional YuE2 length request across boundaries."""
from dataclasses import replace
import json
import sqlite3
from uuid import uuid4

import pytest

from newsrs import backup_bundle, migrate
from newsrs.job_queue import JobConflict
from newsrs.yue_worker import YueRequest, _write_request
from test_access_events import _downgrade
from test_music_retry import interrupted_fixture


def test_worker_request_only_enables_minimum_for_explicit_choice(tmp_path):
    for duration in (5, 45, 120):
        a, b = tmp_path / f'a{duration}', tmp_path / f'b{duration}'
        a.mkdir(); b.mkdir()
        request = YueRequest('Fiktivní text', 'pop', duration)
        _write_request(a, request)
        _write_request(b, replace(request, prevent_early_end=True))
        base, enabled = json.loads((a/'request.json').read_text()), json.loads((b/'request.json').read_text())
        assert 'semantic_sampling' not in base
        assert enabled.pop('semantic_sampling') == {'min_tokens': duration * 25}
        assert enabled == base and (b/'request.json').stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError): YueRequest('text', '', 45, prevent_early_end=1)


def test_queue_retry_idempotency_and_backup_preserve_length_choice(tmp_path, monkeypatch):
    database, engine, queue, spec, client, _, _ = interrupted_fixture(tmp_path, monkeypatch)
    try:
        key = str(uuid4()); chosen = replace(spec, prevent_early_end=True)
        job, created = queue.enqueue(key, chosen)
        assert created and queue.get(job.id).prevent_early_end is True
        with sqlite3.connect(database) as db:
            assert db.execute('SELECT engine,prevent_early_end FROM generation_jobs WHERE id=?', (job.id,)).fetchone() == ('yue2_len', 1)
            # Previously shipped workers only select engine='yue2'.
            assert db.execute("SELECT id FROM generation_jobs WHERE id=? AND status='queued' AND engine='yue2'", (job.id,)).fetchone() is None
        assert client.get('/api/v1/music/jobs/next').json()['job']['id'] == job.id
        assert client.get('/api/v1/music/jobs/next').json()['job']['engine'] == 'yue2'
        assert queue.enqueue(key, chosen)[1] is False
        with pytest.raises(JobConflict): queue.enqueue(key, spec)
        lease = queue.claim(); assert lease.job.id == job.id and lease.job.prevent_early_end is True
        queue.fail(job.id, lease.token, 'worker_error')
        response = client.post(f'/api/v1/music/jobs/{job.id}/retry', json={'request_key':str(uuid4())})
        assert response.status_code == 200, response.text
        child = response.json()['job_id']
        assert queue.get(child).prevent_early_end is True
        listed = {item['id']:item for item in client.get('/api/v1/music/jobs').json()}
        assert listed[job.id]['prevent_early_end'] is True and listed[child]['prevent_early_end'] is True
        with pytest.raises(RuntimeError, match='duration option'): _downgrade(database, '0042_alert_thresholds')
        archive = tmp_path/'test.zip'; backup_bundle.create_backup(tmp_path, archive)
        restore = tmp_path/'restore'; backup_bundle.restore_backup(archive, restore)
        with sqlite3.connect(restore/'newsrs.sqlite3') as db:
            assert db.execute('SELECT prevent_early_end,status FROM generation_jobs WHERE id=?',(child,)).fetchone() == (1, 'interrupted')
    finally:
        engine.dispose()


def test_older_backup_gets_default_and_legacy_fingerprint_is_unchanged(tmp_path, monkeypatch):
    database, engine, queue, spec, *_ = interrupted_fixture(tmp_path, monkeypatch)
    try:
        before = spec.fingerprint()
        assert before == replace(spec, prevent_early_end=False).fingerprint()
        assert before != replace(spec, prevent_early_end=True).fingerprint()
        _downgrade(database, '0042_alert_thresholds')
        archive = tmp_path/'old.zip'; backup_bundle.create_backup(tmp_path, archive, source_schema='0042_alert_thresholds')
        restore = tmp_path/'restored-old'; backup_bundle.restore_backup(archive, restore)
        with sqlite3.connect(restore/'newsrs.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM generation_jobs WHERE prevent_early_end != 0').fetchone() == (0,)
            assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (backup_bundle.SCHEMA,)
    finally:
        engine.dispose()


def test_music_api_accepts_explicit_boolean_and_refuses_changed_duplicate(tmp_path, monkeypatch):
    from sqlalchemy.orm import Session
    from newsrs.models import LyricRevision
    database, engine, queue, spec, client, *_ = interrupted_fixture(tmp_path, monkeypatch)
    try:
        with Session(engine) as session:
            document = session.get(LyricRevision, spec.lyric_revision_id).document_id
        payload = {'request_key':str(uuid4()), 'lyric_document_id':document, 'lyric_revision_id':spec.lyric_revision_id,
                   'duration_seconds':45, 'style':'pop', 'steps':8, 'seed':42, 'prevent_early_end':True}
        response = client.post('/api/v1/music/jobs', json=payload)
        assert response.status_code == 200, response.text
        identifier = response.json()['job_id']
        assert queue.get(identifier).prevent_early_end is True
        assert client.post('/api/v1/music/jobs', json=payload).json()['created'] is False
        assert client.post('/api/v1/music/jobs', json={**payload, 'prevent_early_end':False}).status_code == 409
        assert client.post('/api/v1/music/jobs', json={**payload, 'request_key':str(uuid4()), 'prevent_early_end':1}).status_code == 422
    finally:
        engine.dispose()
