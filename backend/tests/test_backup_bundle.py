from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import zipfile

import pytest
from fastapi.testclient import TestClient

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue
from newsrs.main import app
from test_job_queue import fixture_queue
from test_playlist import make_track


def test_backup_restore_preserves_audio_and_interrupts_unfinished_work(tmp_path, monkeypatch):
    _, _, queue, spec, client, _, _, _, _ = fixture_queue(tmp_path, monkeypatch)
    artifact_id = make_track(tmp_path, queue, spec, 'backup-succeeded')
    first, _ = queue.enqueue('pending-running', spec)
    lease = queue.claim(); assert lease.job.id == first.id
    second, _ = queue.enqueue('pending-queued', spec)
    (tmp_path / 'api-key.txt').write_text('secret-never-include-41')
    models = tmp_path / 'models'; models.mkdir(mode=0o700)
    (models / 'secret-file').write_text('secret-never-include-42')
    target = tmp_path / 'safe-backup.zip'
    summary = create_backup(tmp_path, target)
    assert summary['artifacts'] == 1 and target.stat().st_mode & 0o077 == 0
    with zipfile.ZipFile(target) as archive:
        assert set(archive.namelist()) == {'manifest.json', 'newsrs.sqlite3', f'music-artifacts/{artifact_id}.wav'}
        assert b'secret-never-include-41' not in target.read_bytes()
        assert b'secret-never-include-42' not in target.read_bytes()
    original = target.read_bytes()
    with pytest.raises(BackupError): create_backup(tmp_path, target)
    assert target.read_bytes() == original
    destination = tmp_path / 'restored'
    outcome = restore_backup(target, destination)
    assert outcome == {'artifacts': 1, 'visual_assets': 0, 'music_jobs_interrupted': 2, 'lyric_requests_interrupted': 0}
    assert destination.stat().st_mode & 0o077 == 0
    assert (destination / 'music-artifacts' / f'{artifact_id}.wav').read_bytes() == (tmp_path / 'music-artifacts' / f'{artifact_id}.wav').read_bytes()
    restored_queue = JobQueue(create_sqlite_engine(destination / 'newsrs.sqlite3'))
    assert restored_queue.get(first.id).status == 'interrupted' and restored_queue.get(second.id).status == 'interrupted'
    assert restored_queue.claim() is None
    assert queue.get(first.id).status == 'running' and queue.get(second.id).status == 'queued'
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(destination))
    restored_client = TestClient(app)
    assert restored_client.get('/api/v1/tracks').json()[0]['id'] == artifact_id
    assert restored_client.get(f'/api/v1/tracks/{artifact_id}/audio').status_code == 200
    with pytest.raises(BackupError): restore_backup(target, destination)
    assert (destination / 'music-artifacts' / f'{artifact_id}.wav').is_file()


def test_missing_or_changed_media_fails_without_publishing_backup(tmp_path, monkeypatch):
    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    artifact_id = make_track(tmp_path, queue, spec, 'missing-track')
    audio = tmp_path / 'music-artifacts' / f'{artifact_id}.wav'
    raw = audio.read_bytes(); audio.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    dest = tmp_path / 'not-created.zip'
    with pytest.raises(BackupError): create_backup(tmp_path, dest)
    assert not dest.exists()
    audio.unlink()
    with pytest.raises(BackupError): create_backup(tmp_path, dest)
    assert not dest.exists()


def test_tampered_or_extra_archive_is_rejected_without_destination(tmp_path, monkeypatch):
    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    artifact_id = make_track(tmp_path, queue, spec, 'tamper-track')
    good = tmp_path / 'good.zip'; create_backup(tmp_path, good)
    bad = tmp_path / 'tampered.zip'
    with zipfile.ZipFile(good) as source, zipfile.ZipFile(bad, 'w', compression=zipfile.ZIP_STORED) as dest:
        for name in source.namelist():
            contents = source.read(name)
            if name.endswith('.wav'): contents = contents[:-1] + bytes([contents[-1] ^ 1])
            dest.writestr(name, contents)
    with pytest.raises(BackupError): restore_backup(bad, tmp_path / 'bad-restore')
    assert not (tmp_path / 'bad-restore').exists()
    malicious = tmp_path / 'extra.zip'
    with zipfile.ZipFile(good) as source, zipfile.ZipFile(malicious, 'w', compression=zipfile.ZIP_STORED) as dest:
        for name in source.namelist(): dest.writestr(name, source.read(name))
        dest.writestr('../escape', b'unsafe')
    with pytest.raises(BackupError): restore_backup(malicious, tmp_path / 'malicious-restore')
    assert not (tmp_path / 'escape').exists() and not (tmp_path / 'malicious-restore').exists()


def test_two_simultaneous_restores_never_replace_winner(tmp_path, monkeypatch):
    fixture_queue(tmp_path, monkeypatch)
    archive = tmp_path / 'safe.zip'; create_backup(tmp_path, archive)
    destination = tmp_path / 'restore-race'
    def restore(_):
        try: restore_backup(archive, destination); return 'success'
        except BackupError: return 'rejected'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(restore, range(2))) == ['rejected', 'success']
    assert (destination / 'newsrs.sqlite3').is_file()


def test_local_backup_api_download_and_isolated_restore(tmp_path, monkeypatch):
    from newsrs.backup_api import manager
    _, _, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    artifact = make_track(tmp_path, queue, spec, 'api-backup')
    response = client.post('/api/v1/backups')
    assert response.status_code == 202
    backup_id = response.json()['backup_id']
    manager.thread.join(10)
    assert manager.status()['state'] == 'complete'
    listing = client.get('/api/v1/backups').json()
    assert listing['backups'][0]['id'] == backup_id
    exported = client.get(f'/api/v1/backups/{backup_id}/download')
    assert exported.status_code == 200 and exported.headers['content-type'] == 'application/zip'
    assert client.get('/api/v1/backups/not-an-id/download').status_code == 404
    assert client.post('/api/v1/backups/restore', content=exported.content, headers={'Content-Type': 'application/octet-stream'}).status_code == 415
    restored = client.post('/api/v1/backups/restore', content=exported.content, headers={'Content-Type': 'application/zip'})
    assert restored.status_code == 200 and restored.json()['artifacts'] == 1
    root = Path(restored.json()['directory'])
    assert root.parent == tmp_path / 'restores' and (root / 'music-artifacts' / f'{artifact}.wav').is_file()
    assert client.get('/api/v1/backups').json()['restores'][0]['id'] == restored.json()['restore_id']
    assert client.get('/api/v1/tracks').json()[0]['id'] == artifact
    assert client.post('/api/v1/backups/restore', content=b'not a zip', headers={'Content-Type': 'application/zip'}).status_code == 409
    assert not list((tmp_path / 'backup-incoming').iterdir())


def test_explicit_backup_verification_restores_temporarily_without_changing_live_data(tmp_path, monkeypatch):
    from newsrs.backup_api import verification
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        artifact=make_track(tmp_path,queue,spec,'verify-backup')
        directory=tmp_path/'backups';directory.mkdir(mode=0o700)
        from uuid import uuid4
        identifier=str(uuid4());path=directory/f'{identifier}.zip';create_backup(tmp_path,path)
        before=path.read_bytes()
        assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==202
        verification.thread.join(15)
        status=client.get('/api/v1/backups/verification').json()
        assert status['state']=='complete' and status['result']['artifacts']==1
        assert path.read_bytes()==before and client.get('/api/v1/tracks').json()[0]['id']==artifact
        assert not list(directory.glob('.newsrs-verify-*')) and not (tmp_path/'restores').exists()
        path.write_bytes(b'broken');path.chmod(0o600)
        assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==202
        verification.thread.join(15)
        assert client.get('/api/v1/backups/verification').json()['state']=='failed'
        assert not list(directory.glob('.newsrs-verify-*')) and path.read_bytes()==b'broken'
        missing=str(uuid4())
        assert client.post(f'/api/v1/backups/{missing}/verify').status_code==409
        failed=client.get('/api/v1/backups/verification').json()
        assert failed['state']=='failed' and failed['backup_id']==missing and failed['result'] is None
    finally:
        engine.dispose()


def test_backup_verification_rejects_replaced_archive_and_concurrent_check(tmp_path, monkeypatch):
    import threading
    from uuid import uuid4
    import newsrs.backup_api as api
    _, engine, queue, spec, client, *_=fixture_queue(tmp_path,monkeypatch)
    directory=tmp_path/'backups';directory.mkdir(mode=0o700)
    identifier=str(uuid4());path=directory/f'{identifier}.zip';create_backup(tmp_path,path)
    started=threading.Event();resume=threading.Event();real_restore=api.restore_backup
    def delayed(*args,**kwargs):
        started.set();assert resume.wait(10)
        return real_restore(*args,**kwargs)
    monkeypatch.setattr(api,'restore_backup',delayed)
    try:
        assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==202
        assert started.wait(5)
        assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==409
        path.rename(directory/'old.zip');path.write_bytes(b'replacement');path.chmod(0o600)
        resume.set();api.verification.thread.join(15)
        assert api.verification.status()['state']=='failed'
        assert path.read_bytes()==b'replacement' and not list(directory.glob('.newsrs-verify-*'))
    finally:
        resume.set()
        if api.verification.thread: api.verification.thread.join(15)
        engine.dispose()


def test_backup_verification_reports_insufficient_space_without_publishing(tmp_path, monkeypatch):
    from uuid import uuid4
    import newsrs.backup_api as api
    import newsrs.backup_bundle as bundle
    _, engine, _, _, client, *_=fixture_queue(tmp_path,monkeypatch)
    try:
        directory=tmp_path/'backups';directory.mkdir(mode=0o700)
        identifier=str(uuid4());path=directory/f'{identifier}.zip';create_backup(tmp_path,path)
        before=path.read_bytes()
        def no_space(*_args):raise BackupError('Pro bezpečné dokončení není v cílovém úložišti dost místa.')
        monkeypatch.setattr(bundle,'_require_space',no_space)
        assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==202
        api.verification.thread.join(15)
        state=api.verification.status()
        assert state['state']=='failed' and 'dost místa' in state['error']
        assert path.read_bytes()==before and not list(directory.glob('.newsrs-verify-*')) and not (tmp_path/'restores').exists()
    finally:
        engine.dispose()


def test_backup_verification_rejects_links_and_public_permissions(tmp_path, monkeypatch):
    from uuid import uuid4
    _, engine, _, _, client, *_=fixture_queue(tmp_path,monkeypatch)
    try:
        directory=tmp_path/'backups';directory.mkdir(mode=0o700)
        identifier=str(uuid4());path=directory/f'{identifier}.zip';target=tmp_path/'external.zip'
        create_backup(tmp_path,target)
        path.symlink_to(target)
        assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==409
        path.unlink();os.link(target,path)
        assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==409
        path.unlink();target.rename(path);path.chmod(0o644)
        assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==409
        assert path.exists() and not list(directory.glob('.newsrs-verify-*'))
    finally:
        engine.dispose()


def test_symlinked_audio_and_insufficient_space_fail_safely(tmp_path, monkeypatch):
    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    artifact_id = make_track(tmp_path, queue, spec, 'linked-track')
    audio = tmp_path / 'music-artifacts' / f'{artifact_id}.wav'
    outside = tmp_path / 'external'; outside.write_bytes(audio.read_bytes())
    audio.unlink(); audio.symlink_to(outside)
    with pytest.raises(BackupError): create_backup(tmp_path, tmp_path / 'link.zip')
    assert outside.is_file() and not (tmp_path / 'link.zip').exists()
    audio.unlink(); audio.write_bytes(outside.read_bytes())
    monkeypatch.setattr('newsrs.backup_bundle._require_space', lambda *_: (_ for _ in ()).throw(BackupError('málo místa')))
    with pytest.raises(BackupError, match='málo místa'): create_backup(tmp_path, tmp_path / 'full.zip')
    assert not (tmp_path / 'full.zip').exists()


def test_restore_rejects_duplicate_zip_entries(tmp_path, monkeypatch):
    fixture_queue(tmp_path, monkeypatch)
    good = tmp_path / 'good.zip'; create_backup(tmp_path, good)
    duplicate = tmp_path / 'duplicate.zip'
    with zipfile.ZipFile(good) as source, zipfile.ZipFile(duplicate, 'w', compression=zipfile.ZIP_STORED) as dest:
        for name in source.namelist(): dest.writestr(name, source.read(name))
        with pytest.warns(UserWarning): dest.writestr('manifest.json', source.read('manifest.json'))
    with pytest.raises(BackupError): restore_backup(duplicate, tmp_path / 'rejected')
    assert not (tmp_path / 'rejected').exists()


def test_manifest_schema_version_matches_migration_head():
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from newsrs.backup_bundle import SCHEMA
    config = Config()
    config.set_main_option('script_location', str(Path(__file__).parents[1] / 'newsrs' / 'migrations'))
    assert ScriptDirectory.from_config(config).get_current_head() == SCHEMA
