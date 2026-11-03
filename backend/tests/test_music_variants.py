from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import pytest

from newsrs import music_daemon, music_watch
from newsrs.job_queue import JobSpec
from newsrs.model_catalog import MODEL_IDS, ModelFile
from newsrs.model_downloads import DownloadManager, discard_partials, managed_directory_fd
from test_job_queue import fixture_queue


def test_variant_is_bound_to_queue_idempotency_and_retry(tmp_path, monkeypatch):
    database, engine, queue, spec, client, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr('newsrs.music_api.license_acknowledged', lambda _: True)
    checked = []
    def runtime(model='yue2-3b-q8_0'):
        checked.append(model)
        return SimpleNamespace(model_id=model)
    monkeypatch.setattr('newsrs.music_api.selected_runtime', runtime)
    monkeypatch.setattr('newsrs.music_api.verified_files', lambda _: nullcontext({}))
    payload = {'request_key': str(uuid4()), 'lyric_document_id': lyric['id'],
               'lyric_revision_id': spec.lyric_revision_id, 'duration_seconds': 10, 'steps': 8,
               'seed': 42, 'model': 'yue2-3b-q5_k_m'}
    try:
        assert client.post('/api/v1/music/jobs', json={**payload, 'model':'unrecognized'}).status_code == 422
        response = client.post('/api/v1/music/jobs', json=payload)
        assert response.status_code == 200, response.text
        job_id = response.json()['job_id']
        assert checked == ['yue2-3b-q5_k_m']
        assert queue.get(job_id).model == 'yue2-3b-q5_k_m'
        assert client.post('/api/v1/music/jobs', json=payload).json()['created'] is False
        assert client.post('/api/v1/music/jobs', json={**payload, 'model':'yue2-3b-q6_k'}).status_code == 409
        assert music_watch.pending(database)
        lease = queue.claim(engine='yue2', model='yue2-3b-q5_k_m')
        assert lease.job.id == job_id
        queue.fail(job_id, lease.token, 'worker_error')
        retry = client.post(f'/api/v1/music/jobs/{job_id}/retry', json={'request_key': str(uuid4())})
        assert retry.status_code == 200, retry.text
        assert queue.get(retry.json()['job_id']).model == 'yue2-3b-q5_k_m'
        assert checked[-1] == 'yue2-3b-q5_k_m'
        monkeypatch.setattr('newsrs.music_api.selected_runtime', lambda _: SimpleNamespace(model_id='yue2-3b-q8_0'))
        wrong = client.post('/api/v1/music/jobs', json={**payload, 'request_key':str(uuid4()), 'model':'yue2-3b-q6_k'})
        assert wrong.status_code == 409
    finally:
        engine.dispose()


@pytest.mark.parametrize('model', ['yue2-3b-q5_k_m', 'yue2-3b-q6_k'])
def test_daemon_uses_queued_variant_and_leaves_job_when_missing(tmp_path, monkeypatch, model):
    database, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code == 200
    job, _ = queue.enqueue(str(uuid4()), JobSpec(spec.lyric_revision_id, 'yue2', model, 10, 42))
    seen = []
    monkeypatch.setattr(music_daemon, 'selected_runtime', lambda chosen: seen.append(chosen) or None)
    try:
        assert music_daemon.main() == 2
        assert seen == [model] and queue.get(job.id).status == 'queued'
        monkeypatch.setattr(music_daemon, 'selected_runtime', lambda chosen: SimpleNamespace(model_id=chosen))
        def run(queue_arg, runtime, _root, **_kwargs):
            lease = queue_arg.claim(engine='yue2', model=runtime.model_id)
            assert lease.job.id == job.id
            queue_arg.fail(job.id, lease.token, 'worker_error')
            return SimpleNamespace(status='failed')
        monkeypatch.setattr(music_daemon, 'run_one', run)
        assert music_daemon.main() == 0
        assert queue.get(job.id).status == 'failed'
    finally:
        engine.dispose()


def test_downloader_prepares_only_selected_model_and_shared_vae(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    q5 = ModelFile('q5.gguf', 3, 'a'*64, 'Q5_K_M')
    vae = ModelFile('vae.gguf', 4, 'b'*64, 'F32')
    monkeypatch.setattr('newsrs.model_downloads.files_for_model', lambda model: (q5, vae))
    downloaded = []
    monkeypatch.setattr('newsrs.model_downloads.download_one', lambda _client, _root, file, _cancel, _report: downloaded.append(file.name))
    manager = DownloadManager()
    manager.start('download', 'yue2-3b-q5_k_m')
    manager._thread.join(10)
    assert not manager._thread.is_alive()
    assert downloaded == ['q5.gguf', 'vae.gguf']
    assert manager.status()['state'] == 'complete' and manager.status()['model'] == 'yue2-3b-q5_k_m'


def test_discard_selected_partial_leaves_other_variant_and_finished_files(tmp_path, monkeypatch):
    import os
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    q5 = ModelFile('q5.gguf', 3, 'a'*64, 'Q5_K_M')
    vae = ModelFile('vae.gguf', 4, 'b'*64, 'F32')
    monkeypatch.setattr('newsrs.model_downloads.files_for_model', lambda _: (q5, vae))
    folder = managed_directory_fd()
    try:
        for name in ('q5.gguf.part', 'q6.gguf.part', 'q5.gguf', 'vae.gguf.part'):
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder)
            os.write(fd, b'abc'); os.close(fd)
        assert discard_partials('yue2-3b-q5_k_m') == 6
        assert os.stat('q6.gguf.part', dir_fd=folder).st_size == 3
        assert os.stat('q5.gguf', dir_fd=folder).st_size == 3
        with pytest.raises(FileNotFoundError): os.stat('q5.gguf.part', dir_fd=folder)
        with pytest.raises(FileNotFoundError): os.stat('vae.gguf.part', dir_fd=folder)
    finally:
        os.close(folder)


def test_catalog_variants_are_pinned_and_unknown_model_is_refused(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        variants = client.get('/api/v1/models').json()['variants']
        assert {item['model'] for item in variants} == set(MODEL_IDS)
        assert all(item['sha256'] == MODEL_IDS[item['model']].sha256 for item in variants)
        assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code == 200
        assert client.post('/api/v1/models/download', json={'model':'unexpected'}).status_code == 422
        assert client.post('/api/v1/models/download/reset', json={'confirm':True,'model':'unexpected'}).status_code == 422
    finally:
        engine.dispose()


def test_select_source_with_only_nondefault_variant(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    def runtime(source, model='yue2-3b-q8_0'):
        return SimpleNamespace(model_id=model) if source == 'managed' and model == 'yue2-3b-q6_k' else None
    monkeypatch.setattr('newsrs.models_api.runtime_for_source', runtime)
    monkeypatch.setattr('newsrs.models_api.verified_files', lambda _: nullcontext({}))
    monkeypatch.setattr('newsrs.models_api.verify_unchanged', lambda _: None)
    try:
        assert client.post('/api/v1/models/acknowledgment', json={'acknowledge':True}).status_code == 200
        assert client.post('/api/v1/models/select', json={'source':'managed','expected_revision':0}).status_code == 409
        result = client.post('/api/v1/models/select', json={'source':'managed','expected_revision':0,'model':'yue2-3b-q6_k'})
        assert result.status_code == 200
        catalog = client.get('/api/v1/models').json()
        assert catalog['selected_source'] == 'managed'
        assert next(v for v in catalog['variants'] if v['model'] == 'yue2-3b-q6_k')['sources'][1]['detected']
        assert not next(v for v in catalog['variants'] if v['model'] == 'yue2-3b-q8_0')['sources'][1]['detected']
    finally:
        engine.dispose()


def test_variant_survives_backup_without_starting_restored_queue(tmp_path, monkeypatch):
    from newsrs import backup_bundle
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue
    _, engine, queue, spec, _, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        job, _ = queue.enqueue(str(uuid4()), JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q6_k', 10, 42))
        archive = tmp_path/'variant-backup.zip'
        backup_bundle.create_backup(tmp_path, archive)
        destination = tmp_path/'restored'
        backup_bundle.restore_backup(archive, destination)
        restored_engine = create_sqlite_engine(destination/'newsrs.sqlite3')
        try:
            restored = JobQueue(restored_engine).get(job.id)
            assert restored.model == 'yue2-3b-q6_k' and restored.status == 'interrupted'
            assert JobQueue(restored_engine).claim() is None
            assert queue.get(job.id).status == 'queued'
        finally:
            restored_engine.dispose()
    finally:
        engine.dispose()
