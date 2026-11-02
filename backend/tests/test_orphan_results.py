import hashlib
import os
from pathlib import Path
import sqlite3
import struct
import wave
from uuid import uuid4

from fastapi.testclient import TestClient

from newsrs.job_queue import JobSpec
from newsrs.main import app
from test_job_queue import fixture_queue
from newsrs.yue_worker import inspect_wav_fd


def make_job(queue, spec, key):
    job, _ = queue.enqueue(key, JobSpec(spec.lyric_revision_id, 'yue2', 'model', 10, 42))
    lease = queue.claim()
    return job, lease


def write_wav(root: Path, job_id: str):
    folder = root / 'music-artifacts'; folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / f'{job_id}.wav'
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(b'\0' * 48000 * 4)
    path.chmod(0o600)
    return path


def test_unregistered_terminal_result_can_be_reviewed_without_changing_job(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'orphan')
        path = write_wav(tmp_path, job.id)
        assert client.get('/api/v1/music/recovery/unregistered').json()['items'] == []
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 404
        queue.fail(job.id, lease.token, 'worker_error')
        scan = client.get('/api/v1/music/recovery/unregistered').json()
        assert scan['items'] == [{'job_id': job.id, 'title': 'Píseň', 'status': 'failed', 'file_state': 'candidate'}]
        result = client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download')
        assert result.status_code == 200 and result.content == path.read_bytes()
        assert result.headers['content-disposition'].startswith('attachment;')
        assert result.headers['etag'] == f'"{hashlib.sha256(result.content).hexdigest()}"'
        assert result.headers['cache-control'] == 'no-store'
        assert queue.get(job.id).status == 'failed'
        assert client.get('/api/v1/tracks').json() == []
        remote = TestClient(app, base_url='http://127.0.0.1:18765', client=('192.0.2.1', 1234))
        assert remote.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 403
    finally:
        engine.dispose()


def test_symlinks_hardlinks_permissions_and_bad_wav_are_not_exported(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'unsafe'); queue.fail(job.id, lease.token, 'worker_error')
        path = write_wav(tmp_path, job.id)
        extra = path.parent / 'second-link'; os.link(path, extra)
        assert client.get('/api/v1/music/recovery/unregistered').json()['items'][0]['file_state'] == 'needs_review'
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 409
        extra.unlink(); path.chmod(0o644)
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 409
        path.chmod(0o600); path.write_bytes(b'RIFF' + b'\x00' * 60)
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 409
        path.unlink(); path.symlink_to('/etc/passwd')
        assert client.get('/api/v1/music/recovery/unregistered').json()['items'][0]['file_state'] == 'needs_review'
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 409
        path.unlink(); path = write_wav(tmp_path, job.id)
        raw = bytearray(path.read_bytes()); raw[40:44] = struct.pack('<I', 0xfffffffc); path.write_bytes(raw)
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 409
        assert client.get('/api/v1/music/recovery/unregistered/not-a-uuid/download').status_code == 404
    finally:
        engine.dispose()


def test_interrupted_atomic_publication_with_own_partial_is_exportable(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'crash-after-link')
        path = write_wav(tmp_path, job.id)
        partial = path.parent / f'.{job.id}.{uuid4()}.partial'
        os.link(path, partial)
        queue.fail(job.id, lease.token, 'worker_error')
        assert client.get('/api/v1/music/recovery/unregistered').json()['items'][0]['file_state'] == 'candidate'
        result = client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download')
        assert result.status_code == 200 and result.content == path.read_bytes()
        assert path.exists() and partial.exists() and os.stat(path).st_nlink == 2
        extra = path.parent / 'unexpected-third-link'; os.link(path, extra)
        assert client.get('/api/v1/music/recovery/unregistered').json()['items'][0]['file_state'] == 'needs_review'
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 409
    finally:
        engine.dispose()


def test_export_rechecks_job_and_file_after_validation(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'changes'); path = write_wav(tmp_path, job.id)
        queue.fail(job.id, lease.token, 'worker_error')
        def changed_file(fd):
            metadata = inspect_wav_fd(fd)
            with path.open('r+b') as output:
                output.seek(-1, 2); output.write(b'\x01')
            return metadata
        monkeypatch.setattr('newsrs.orphan_results.inspect_wav_fd', changed_file)
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 409
        def changed_job(fd):
            metadata = inspect_wav_fd(fd)
            with sqlite3.connect(tmp_path / 'newsrs.sqlite3', timeout=1) as db:
                db.execute("UPDATE generation_jobs SET status='queued' WHERE id=?", (job.id,))
            return metadata
        monkeypatch.setattr('newsrs.orphan_results.inspect_wav_fd', changed_job)
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 404
        assert path.exists()
    finally:
        engine.dispose()
