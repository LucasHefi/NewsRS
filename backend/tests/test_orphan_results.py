import hashlib
import asyncio
import os
from pathlib import Path
import sqlite3
import struct
import wave
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from fastapi import HTTPException, Request
import pytest
from sqlalchemy.orm import Session

from newsrs.job_queue import JobSpec
from newsrs.main import app
from test_job_queue import fixture_queue
from newsrs.yue_worker import inspect_wav_fd
from newsrs.models import utc_now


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


def test_expired_worker_partial_can_be_reviewed_without_retry(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'expired-partial')
        final = write_wav(tmp_path, job.id)
        partial = final.with_name(f'.{job.id}.{lease.token}.partial')
        final.rename(partial)
        queue.clock = lambda: utc_now() + timedelta(hours=1)
        assert queue.recover_expired() == 1
        assert queue.get(job.id).status == 'interrupted'
        scan = client.get(f'/api/v1/music/recovery/unregistered/{job.id}/partials').json()
        assert len(scan['items']) == 1
        result = client.get(f"/api/v1/music/recovery/unregistered/{job.id}/partials/{scan['items'][0]['id']}/download")
        assert result.status_code == 200 and result.content == partial.read_bytes()
        assert queue.get(job.id).status == 'interrupted'
        assert partial.exists() and not final.exists()
    finally:
        engine.dispose()


def test_recovery_export_slots_remain_held_until_stream_finishes(tmp_path, monkeypatch):
    from newsrs.orphan_results import download_partial, download_unregistered
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    responses = []
    try:
        job, lease = make_job(queue, spec, 'partial-stream-limit')
        final = write_wav(tmp_path, job.id)
        final.rename(final.with_name(f'.{job.id}.{lease.token}.partial'))
        write_wav(tmp_path, job.id)
        queue.fail(job.id, lease.token, 'worker_error')
        item = client.get(f'/api/v1/music/recovery/unregistered/{job.id}/partials').json()['items'][0]
        request = Request({'type': 'http', 'client': ('127.0.0.1', 1234), 'headers': []})
        with Session(engine) as session:
            responses.append(download_unregistered(job.id, request, session))
            responses.append(download_partial(job.id, item['id'], request, session))
            with pytest.raises(HTTPException) as exc:
                download_partial(job.id, item['id'], request, session)
            assert exc.value.status_code == 429
        async def finish():
            async def receive(): return {'type': 'http.disconnect'}
            async def send(_message): pass
            while responses:
                response = responses.pop()
                await response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send)
        asyncio.run(finish())
    finally:
        # Failure cleanup keeps the shared semaphore and file descriptors usable for other tests.
        for response in responses:
            os.close(response._fd)
            from newsrs.orphan_results import _verify_slots
            _verify_slots.release()
        engine.dispose()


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


def test_partial_only_recovery_is_explicit_and_hides_worker_token(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'partial-only')
        path = write_wav(tmp_path, job.id)
        partial = path.parent / f'.{job.id}.{lease.token}.partial'
        path.rename(partial)
        url = f'/api/v1/music/recovery/unregistered/{job.id}/partials'
        assert client.get(url).status_code == 404
        queue.fail(job.id, lease.token, 'worker_error')
        assert client.get('/api/v1/music/recovery/unregistered').json()['items'][0]['file_state'] == 'no_final'
        listing = client.get(url)
        assert listing.status_code == 200 and listing.headers['cache-control'] == 'private, no-store'
        assert lease.token not in listing.text and partial.name not in listing.text
        candidate = listing.json()['items'][0]
        assert candidate['file_state'] == 'candidate' and len(candidate['id']) == 64
        response = client.get(url + '/' + candidate['id'] + '/download')
        assert response.status_code == 200 and response.content == partial.read_bytes()
        assert lease.token not in str(response.headers) and partial.exists()
        assert queue.get(job.id).status == 'failed'
        remote = TestClient(app, base_url='http://127.0.0.1:18765', client=('192.0.2.1', 1234))
        assert remote.get(url + '/' + candidate['id'] + '/download').status_code == 403
    finally:
        engine.dispose()


def test_partial_recovery_rejects_unsafe_incomplete_and_changed_files(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'partial-invalid')
        path = write_wav(tmp_path, job.id)
        partial = path.parent / f'.{job.id}.{lease.token}.partial'
        path.rename(partial); queue.fail(job.id, lease.token, 'worker_error')
        url = f'/api/v1/music/recovery/unregistered/{job.id}/partials'
        ident = client.get(url).json()['items'][0]['id']
        link = url + '/' + ident + '/download'
        monkeypatch.setattr('newsrs.orphan_results.MAX_PARTIAL_EXPORT_BYTES', 100)
        assert client.get(url).json()['items'][0]['file_state'] == 'needs_review'
        assert client.get(link).status_code == 409
        monkeypatch.setattr('newsrs.orphan_results.MAX_PARTIAL_EXPORT_BYTES', 128 * 1024 * 1024)
        partial.chmod(0o644)
        assert client.get(url).json()['items'][0]['file_state'] == 'needs_review'
        assert client.get(link).status_code == 409
        partial.chmod(0o600)
        extra = partial.parent / 'unexpected-link'; os.link(partial, extra)
        assert client.get(link).status_code == 409
        extra.unlink()
        original = partial.read_bytes(); partial.write_bytes(original[:-1])
        assert client.get(link).status_code == 409
        partial.write_bytes(original)
        def changed(fd):
            metadata = inspect_wav_fd(fd)
            with partial.open('r+b') as output:
                output.seek(-1, 2); output.write(b'\x01')
            return metadata
        monkeypatch.setattr('newsrs.orphan_results.inspect_wav_fd', changed)
        assert client.get(link).status_code == 409
        assert partial.exists()
        def changed_job(fd):
            metadata = inspect_wav_fd(fd)
            with sqlite3.connect(tmp_path / 'newsrs.sqlite3', timeout=1) as db:
                db.execute("UPDATE generation_jobs SET status='queued' WHERE id=?", (job.id,))
            return metadata
        monkeypatch.setattr('newsrs.orphan_results.inspect_wav_fd', changed_job)
        assert client.get(link).status_code == 404
        with sqlite3.connect(tmp_path / 'newsrs.sqlite3', timeout=1) as db:
            db.execute("UPDATE generation_jobs SET status='failed' WHERE id=?", (job.id,))
        partial.unlink(); partial.symlink_to('/etc/passwd')
        assert client.get(link).status_code == 409
    finally:
        engine.dispose()


def test_partial_scan_is_bounded_and_missing_jobs_do_not_disclose_files(tmp_path, monkeypatch):
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'partial-limit')
        folder = tmp_path / 'music-artifacts'; folder.mkdir(mode=0o700, exist_ok=True)
        (folder / 'one').write_text('1'); (folder / 'two').write_text('2')
        queue.fail(job.id, lease.token, 'worker_error')
        monkeypatch.setattr('newsrs.orphan_results.PARTIAL_SCAN_LIMIT', 1)
        assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/partials').status_code == 409
        assert client.get(f'/api/v1/music/recovery/unregistered/{uuid4()}/partials').status_code == 404
    finally:
        engine.dispose()


def test_partial_download_streams_verified_copy_even_if_source_changes_later(tmp_path, monkeypatch):
    import newsrs.orphan_results as recovery
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'partial-snapshot')
        path = write_wav(tmp_path, job.id)
        partial = path.parent / f'.{job.id}.{lease.token}.partial'
        path.rename(partial); original = partial.read_bytes(); queue.fail(job.id, lease.token, 'worker_error')
        url = f'/api/v1/music/recovery/unregistered/{job.id}/partials'
        ident = client.get(url).json()['items'][0]['id']
        real_response = recovery._RecoveryFdResponse
        def change_source_then_respond(*args, **kwargs):
            with partial.open('r+b') as output:
                output.seek(-1, 2); output.write(b'\x01')
            return real_response(*args, **kwargs)
        monkeypatch.setattr(recovery, '_RecoveryFdResponse', change_source_then_respond)
        result = client.get(url + '/' + ident + '/download')
        assert result.status_code == 200 and result.content == original
        assert partial.read_bytes() != original
    finally:
        engine.dispose()


def test_final_download_streams_verified_copy_even_if_source_changes_later(tmp_path, monkeypatch):
    import newsrs.orphan_results as recovery
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'final-snapshot')
        path = write_wav(tmp_path, job.id); original = path.read_bytes()
        queue.fail(job.id, lease.token, 'worker_error')
        real_response = recovery._RecoveryFdResponse
        def change_source_then_respond(*args, **kwargs):
            with path.open('r+b') as output:
                output.seek(-1, 2); output.write(b'\x01')
            return real_response(*args, **kwargs)
        monkeypatch.setattr(recovery, '_RecoveryFdResponse', change_source_then_respond)
        result = client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download')
        assert result.status_code == 200 and result.content == original
        assert result.headers['etag'] == f'"{hashlib.sha256(original).hexdigest()}"'
        assert path.read_bytes() != original and queue.get(job.id).status == 'failed'
    finally:
        engine.dispose()


def test_final_export_reports_temporary_storage_failure_without_changing_source(tmp_path, monkeypatch):
    import newsrs.orphan_results as recovery
    _database, engine, queue, spec, _client, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        job, lease = make_job(queue, spec, 'final-no-temp-space')
        path = write_wav(tmp_path, job.id); original = path.read_bytes()
        queue.fail(job.id, lease.token, 'worker_error')
        original_temporary_file = recovery.tempfile.TemporaryFile
        def fail(*_args, **_kwargs): raise OSError('temporary storage unavailable')
        monkeypatch.setattr(recovery.tempfile, 'TemporaryFile', fail)
        url = f'/api/v1/music/recovery/unregistered/{job.id}/download'
        for _ in range(3): assert client.get(url).status_code == 409
        assert path.read_bytes() == original and queue.get(job.id).status == 'failed'
        monkeypatch.setattr(recovery.tempfile, 'TemporaryFile', original_temporary_file)
        assert client.get(url).content == original
    finally:
        engine.dispose()


@pytest.mark.skipif(not __import__('sys').platform.startswith('linux'), reason='Linux worker lock and hard links')
def test_completed_work_link_cleanup_preserves_artifact_and_unknown_files(tmp_path, monkeypatch):
    from test_playlist import make_track
    from newsrs.music_lock import quiet_music
    _database, engine, queue, spec, _, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    try:
        track = make_track(tmp_path, queue, spec, 'completed-leftover')
        final = tmp_path / 'music-artifacts' / f'{track}.wav'
        final.chmod(0o600)
        original = final.read_bytes()
        partial = final.with_name(f'.{track}.{uuid4()}.partial')
        os.link(final, partial)
        other = final.with_name(f'.{track}.{uuid4()}.partial')
        other.write_bytes(original); other.chmod(0o600)
        running, lease = make_job(queue, spec, 'not-complete')
        unregistered = write_wav(tmp_path, running.id)
        pending = unregistered.with_name(f'.{running.id}.{lease.token}.partial')
        os.link(unregistered, pending)
        url = '/api/v1/music/recovery/completed-work-links'
        extra = final.with_name('third-hard-link.wav')
        os.link(final, extra)
        assert client.get(url).json() == {'count':0, 'truncated':False}
        assert client.post(url + '/cleanup').json() == {'count':0, 'truncated':False}
        assert partial.exists() and extra.exists()
        extra.unlink()
        assert client.get(url).json() == {'count':1, 'truncated':False}
        with quiet_music(tmp_path):
            assert client.post(url + '/cleanup').status_code == 409
        assert partial.exists() and final.read_bytes() == original
        result = client.post(url + '/cleanup')
        assert result.status_code == 200 and result.json() == {'count':1, 'truncated':False}
        assert not partial.exists() and final.read_bytes() == original and final.stat().st_nlink == 1
        assert other.exists() and pending.exists() and unregistered.exists()
        assert client.get(url).json() == {'count':0, 'truncated':False}
        assert client.get('/api/v1/tracks').json()[0]['file_present'] is True
    finally:
        engine.dispose()
