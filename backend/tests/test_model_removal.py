from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import fcntl
import os
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.model_catalog import FILES, MODEL_IDS, REVISION
from test_job_queue import fixture_queue

MODEL = 'yue2-3b-q8_0'
OTHER = 'yue2-3b-q6_k'


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    _, engine, queue, spec, _, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, client=('127.0.0.1', 1234))
    root = tmp_path / 'models' / 'yue2-gguf' / REVISION
    root.mkdir(mode=0o700, parents=True)
    for parent in (root.parent, root.parent.parent): parent.chmod(0o700)
    target = root / MODEL_IDS[MODEL].name; target.write_bytes(b'fake model'); target.chmod(0o600)
    vae = root / FILES[1].name; vae.write_bytes(b'shared vae'); vae.chmod(0o600)
    other = root / MODEL_IDS[OTHER].name; other.write_bytes(b'other variant'); other.chmod(0o600)
    partial = root / (target.name + '.part'); partial.write_bytes(b'partial'); partial.chmod(0o600)
    yield client, root, target, vae, other, partial, queue, spec, lyric
    engine.dispose()


def identity(client, model=MODEL):
    catalog = client.get('/api/v1/models').json()
    return next(row for row in catalog['variants'] if row['model'] == model)['sources'][1]['removal_identity']


def remove(client, token, model=MODEL, **change):
    return client.post('/api/v1/models/managed/remove', json={'model': model, 'expected_identity': token, 'confirm': True, **change})


def test_remove_only_selected_model_after_confirmation(prepared):
    client, root, target, vae, other, partial, *_ = prepared
    token = identity(client)
    assert token and len(token) == 64
    assert remove(client, token, confirm=False).status_code == 422 and target.exists()
    response = remove(client, token)
    assert response.status_code == 200 and response.json() == {'model': MODEL, 'removed_bytes': 10}
    assert response.headers['cache-control'] == 'no-store'
    assert not target.exists() and vae.read_bytes() == b'shared vae' and other.read_bytes() == b'other variant'
    assert partial.read_bytes() == b'partial' and identity(client) is None
    assert remove(client, token).status_code == 409


def test_changed_file_is_not_removed(prepared):
    client, _, target, *_ = prepared
    token = identity(client); target.write_bytes(b'changed since confirmation')
    assert remove(client, token).status_code == 409 and target.read_bytes() == b'changed since confirmation'


@pytest.mark.parametrize('kind', ['symlink', 'hardlink', 'public'])
def test_unsafe_file_is_not_removable(prepared, kind):
    client, root, target, *_ = prepared
    token = identity(client)
    outside = root.parent / 'outside'; outside.write_bytes(b'untouched'); outside.chmod(0o600)
    if kind == 'public': target.chmod(0o644)
    else:
        target.unlink()
        if kind == 'symlink': target.symlink_to(outside)
        else: os.link(outside, target)
    assert identity(client) is None and remove(client, token).status_code == 409
    assert outside.read_bytes() == b'untouched' and target.exists()


def test_active_download_worker_or_matching_queue_prevents_removal(prepared):
    client, root, target, _, _, _, queue, spec, _ = prepared
    token = identity(client)
    for path in (root / '.download.lock', root.parent.parent.parent / '.music-worker.lock', root.parent.parent.parent / '.music-watch.lock'):
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert remove(client, token).status_code == 409 and target.exists()
        finally: os.close(fd)
    job, _ = queue.enqueue(str(uuid4()), replace(spec, engine='yue2', model=MODEL, duration_seconds=10))
    assert remove(client, token).status_code == 409 and target.exists()
    queue.cancel(job.id)
    experiment, _ = queue.enqueue(str(uuid4()), replace(spec, engine='yue2', model=MODEL, duration_seconds=10, prevent_early_end=True))
    assert remove(client, token).status_code == 409 and target.exists()
    queue.cancel(experiment.id)
    assert remove(client, token).status_code == 200


def test_queued_other_variant_is_preserved(prepared):
    client, _, target, vae, other, _, queue, spec, _ = prepared
    job, _ = queue.enqueue(str(uuid4()), replace(spec, engine='yue2', model=OTHER, duration_seconds=10))
    assert remove(client, identity(client)).status_code == 200
    assert not target.exists() and vae.exists() and other.exists() and queue.get(job.id).status == 'queued'


def test_nonlocal_and_unconfirmed_requests_cannot_remove(prepared):
    client, _, target, *_ = prepared
    token = identity(client)
    remote = TestClient(app, client=('192.0.2.7', 1234))
    assert remove(remote, token).status_code == 403
    assert client.post('/api/v1/models/managed/remove', json={'model': MODEL, 'expected_identity': token, 'confirm': True}, headers={'Origin': 'https://invalid.example'}).status_code == 403
    assert target.exists()


def test_reset_requires_local_confirmed_request(prepared):
    client, _, target, vae, _, partial, *_ = prepared
    remote = TestClient(app, client=('192.0.2.7', 1234))
    body = {'confirm': True, 'model': MODEL}
    assert remote.post('/api/v1/models/download/reset', json=body).status_code == 403
    assert client.post('/api/v1/models/download/reset', json={**body, 'confirm': False}).status_code == 422
    assert partial.exists()
    response = client.post('/api/v1/models/download/reset', json=body)
    assert response.status_code == 200 and response.json()['removed_bytes'] == 7
    assert response.headers['cache-control'] == 'no-store'
    assert not partial.exists() and target.exists() and vae.exists()


def test_inflight_submission_and_removal_are_serialized(prepared, monkeypatch):
    client, _, target, _, _, _, queue, spec, lyric = prepared
    token = identity(client); entered = Event(); release = Event()
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr('newsrs.music_api.license_acknowledged', lambda _: True)
    monkeypatch.setattr('newsrs.music_api.selected_runtime', lambda: SimpleNamespace(model_id=MODEL))
    @contextmanager
    def wait_for_check(_):
        entered.set(); assert release.wait(10)
        yield {}
    monkeypatch.setattr('newsrs.music_api.verified_files', wait_for_check)
    body = {'request_key': str(uuid4()), 'lyric_document_id': lyric['id'], 'lyric_revision_id': spec.lyric_revision_id,
            'model': MODEL, 'duration_seconds': 10, 'seed': 42, 'style': 'pop', 'steps': 8}
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(lambda: client.post('/api/v1/music/jobs', json=body))
            assert entered.wait(10)
            assert remove(client, token).status_code == 409 and target.exists()
            release.set()
            assert result.result(timeout=10).status_code == 200
        assert remove(client, token).status_code == 409 and target.exists()
    finally:
        release.set()
