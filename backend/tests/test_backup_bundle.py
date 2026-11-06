from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
from threading import Event
import zipfile

import pytest
from fastapi.testclient import TestClient

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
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


def test_restored_playlist_preserves_provenance_and_rechecks_revocation(tmp_path, monkeypatch):
    _, engine, queue, spec, client, _, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    try:
        artifact = make_track(tmp_path, queue, spec, 'restore-provenance')
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        response = client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': 0})
        assert response.status_code == 201
        entry = response.json()['entries'][0]['id']
        original_audio = client.get(f'/api/v1/playlist/entries/{entry}/audio')
        assert original_audio.status_code == 200
        archive = tmp_path / 'provenance.zip'
        create_backup(tmp_path, archive)
        restored = tmp_path / 'restored-provenance'
        restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        recovered = TestClient(app)
        restored_lyric = next(item for item in recovered.get('/api/v1/lyrics').json() if item['id'] == lyric['id'])
        assert restored_lyric['current']['id'] == spec.lyric_revision_id
        assert restored_lyric['sources_current'] is True
        assert restored_lyric['sources'][0]['article_revision_id'] == article['current_revision_id']
        restored_job = next(item for item in recovered.get('/api/v1/music/jobs').json() if item['id'] == artifact)
        assert restored_job['lyric_revision_id'] == spec.lyric_revision_id
        restored_playlist = recovered.get('/api/v1/playlist').json()
        assert restored_playlist['entries'][0]['id'] == entry
        assert restored_playlist['entries'][0]['artifact_id'] == artifact
        assert recovered.get(f'/api/v1/playlist/entries/{entry}/audio').content == original_audio.content
        assert recovered.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'rejected'}).status_code == 200
        assert recovered.get(f'/api/v1/playlist/entries/{entry}/audio').status_code == 409
        assert recovered.get('/api/v1/playlist').json()['entries'][0]['source_current'] is False
        assert recovered.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}).status_code == 200
        assert recovered.get(f'/api/v1/playlist/entries/{entry}/audio').status_code == 409
        new_lyric = recovered.post('/api/v1/lyrics', json={
            'article_id': article['id'], 'article_revision_id': article['current_revision_id'],
            'title': 'Nový text', 'body': 'Nová sloka',
        })
        assert new_lyric.status_code == 201 and new_lyric.json()['sources_current'] is True
        revision = new_lyric.json()['current']['id']
        approval = recovered.post(f"/api/v1/lyrics/{new_lyric.json()['id']}/approval", json={'expected_revision_id': revision})
        assert approval.status_code == 200
        revision = approval.json()['current']['id']
        restored_engine = create_sqlite_engine(restored / 'newsrs.sqlite3')
        try:
            new_artifact = make_track(restored, JobQueue(restored_engine), JobSpec(revision, 'yue2', 'model', 10, 42), 'restored-new-source')
        finally:
            restored_engine.dispose()
        assert recovered.post(f'/api/v1/tracks/{new_artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        updated = recovered.post('/api/v1/playlist/entries', json={'artifact_id': new_artifact, 'expected_revision': 1})
        assert updated.status_code == 201
        new_entry = updated.json()['entries'][1]['id']
        assert recovered.get(f'/api/v1/playlist/entries/{new_entry}/audio').status_code == 200
        assert recovered.get(f'/api/v1/playlist/entries/{entry}/audio').status_code == 409
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
        assert client.get(f'/api/v1/playlist/entries/{entry}/audio').status_code == 200
    finally:
        engine.dispose()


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


@pytest.mark.skipif(sys.platform == 'win32', reason='Exercises Linux private modes and symlink rejection')
def test_restore_local_archive_without_upload_copy(tmp_path, monkeypatch):
    from newsrs import backup_api
    from newsrs.backup_bundle import create_backup
    from uuid import uuid4
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    artifact = make_track(tmp_path, queue, spec, 'local-restore')
    backups = tmp_path / 'backups'; backups.mkdir(mode=0o700)
    identifier = str(uuid4()); archive = backups / f'{identifier}.zip'
    create_backup(tmp_path, archive)
    before = archive.read_bytes()
    monkeypatch.setattr(backup_api, 'MAX_UPLOAD', 1)
    assert client.post('/api/v1/backups/restore', content=before, headers={'Content-Type':'application/zip'}).status_code == 413
    restored = client.post(f'/api/v1/backups/{identifier}/restore-local')
    assert restored.status_code == 200 and restored.json()['artifacts'] == 1
    directory = Path(restored.json()['directory'])
    assert directory.parent == tmp_path / 'restores'
    assert (directory / 'music-artifacts' / f'{artifact}.wav').read_bytes() == (tmp_path / 'music-artifacts' / f'{artifact}.wav').read_bytes()
    assert archive.read_bytes() == before and client.get('/api/v1/tracks').json()[0]['id'] == artifact
    assert not (tmp_path / 'backup-incoming').exists()
    assert client.post('/api/v1/backups/not-an-id/restore-local').status_code == 404
    assert client.post(f'/api/v1/backups/{uuid4()}/restore-local').status_code == 404
    link = backups / f'{uuid4()}.zip'; link.symlink_to(archive)
    assert client.post(f'/api/v1/backups/{link.stem}/restore-local').status_code == 409
    bad = backups / f'{uuid4()}.zip'; bad.write_bytes(b'not a backup'); bad.chmod(0o600)
    assert client.post(f'/api/v1/backups/{bad.stem}/restore-local').status_code == 409
    assert len(client.get('/api/v1/backups').json()['restores']) == 1
    engine.dispose()


@pytest.mark.skipif(sys.platform == 'win32', reason='Windows read handles deny replacement during restore')
def test_local_restore_uses_open_archive_when_path_is_replaced(tmp_path, monkeypatch):
    from newsrs import backup_api
    from uuid import uuid4
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    first = make_track(tmp_path, queue, spec, 'restore-open-first')
    backups = tmp_path / 'backups'; backups.mkdir(mode=0o700)
    identifier = str(uuid4()); archive = backups / f'{identifier}.zip'
    create_backup(tmp_path, archive)
    second = make_track(tmp_path, queue, spec, 'restore-open-second')
    replacement = backups / f'{uuid4()}.zip'; create_backup(tmp_path, replacement)
    started, release = Event(), Event()
    restore = backup_api.restore_backup
    def delayed(source, destination, *, source_fd):
        started.set()
        if not release.wait(10): raise RuntimeError('test worker was not released')
        return restore(source, destination, source_fd=source_fd)
    monkeypatch.setattr(backup_api, 'restore_backup', delayed)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(client.post, f'/api/v1/backups/{identifier}/restore-local')
            try:
                assert started.wait(10)
                os.replace(replacement, archive)
            finally:
                release.set()
            result = pending.result(timeout=20)
        assert result.status_code == 200 and result.json()['artifacts'] == 1
        restored = Path(result.json()['directory']) / 'music-artifacts'
        assert (restored / f'{first}.wav').is_file() and not (restored / f'{second}.wav').exists()
        assert len(client.get('/api/v1/tracks').json()) == 2
    finally:
        client.close(); engine.dispose()


def test_backup_list_pages_include_older_safe_files(tmp_path, monkeypatch):
    from uuid import UUID
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    folder = tmp_path / 'backups'; folder.mkdir(mode=0o700)
    ids = [str(UUID(int=index + 1)) for index in range(205)]
    for index, identifier in enumerate(ids):
        path = folder / f'{identifier}.zip'; path.write_bytes(b'test'); path.chmod(0o600)
        os.utime(path, (100000 + index, 100000 + index))
    unsafe = folder / f'{UUID(int=500)}.zip'; unsafe.symlink_to(folder / f'{ids[0]}.zip')
    first = client.get('/api/v1/backups').json()
    second = client.get('/api/v1/backups?offset=200').json()
    assert first['backup_offset'] == 0 and first['next_backup_offset'] == 200
    assert second['backup_offset'] == 200 and second['next_backup_offset'] is None
    assert [item['id'] for item in first['backups'] + second['backups']] == list(reversed(ids))
    assert client.get('/api/v1/backups?offset=-1').status_code == 422
    assert client.get('/api/v1/backups?offset=1000001').status_code == 422
    restores = tmp_path / 'restores'; restores.mkdir(mode=0o700, exist_ok=True)
    for index, identifier in enumerate(ids):
        directory = restores / identifier; directory.mkdir(mode=0o700)
        database = directory / 'newsrs.sqlite3'; database.write_bytes(b'synthetic'); database.chmod(0o600)
        os.utime(directory, (200000 + index, 200000 + index))
    (restores / str(UUID(int=500))).symlink_to(restores / ids[0], target_is_directory=True)
    first = client.get('/api/v1/backups?offset=200&restore_offset=0').json()
    second = client.get('/api/v1/backups?offset=0&restore_offset=200').json()
    assert first['restore_offset'] == 0 and first['next_restore_offset'] == 200
    assert second['restore_offset'] == 200 and second['next_restore_offset'] is None
    assert [item['id'] for item in first['restores'] + second['restores']] == list(reversed(ids))
    assert len(first['backups']) == 5 and len(second['backups']) == 200
    assert client.get('/api/v1/backups?restore_offset=-1').status_code == 422
    assert client.get('/api/v1/backups?restore_offset=1000001').status_code == 422
    engine.dispose()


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
        assert client.get('/api/v1/backups/verification/leftovers').status_code==409
        path.rename(directory/'old.zip');path.write_bytes(b'replacement');path.chmod(0o600)
        resume.set();api.verification.thread.join(15)
        assert api.verification.status()['state']=='failed'
        assert path.read_bytes()==b'replacement' and not list(directory.glob('.newsrs-verify-*'))
    finally:
        resume.set()
        if api.verification.thread: api.verification.thread.join(15)
        engine.dispose()


def test_explicit_cleanup_only_removes_marked_safe_verification_tree(tmp_path, monkeypatch):
    from newsrs import backup_verify_cleanup as cleanup
    _,engine,_,_,client,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        root=tmp_path/'backups';root.mkdir(mode=0o700)
        marked=root/'.newsrs-verify-12345678';marked.mkdir(mode=0o700)
        cleanup.mark(marked,'a'*32)
        child=marked/'restored';child.mkdir(mode=0o700)
        content=child/'newsrs.sqlite3';content.write_bytes(b'synthetic private data');content.chmod(0o600)
        unmarked=root/'.newsrs-verify-abcdefgh';unmarked.mkdir(mode=0o700)
        backup=root/'keep.zip';backup.write_bytes(b'do-not-delete');backup.chmod(0o600)
        listing=client.get('/api/v1/backups/verification/leftovers').json()
        ready=next(row for row in listing['items'] if row['name']==marked.name)
        manual=next(row for row in listing['items'] if row['name']==unmarked.name)
        assert ready['state']=='ready' and ready['token']=='a'*32 and manual['state']=='manual'
        endpoint='/api/v1/backups/verification/leftovers/remove'
        assert client.post(endpoint,json={'name':marked.name,'token':'a'*32,'revision':ready['revision'],'confirmed':False}).status_code==422
        assert client.post(endpoint,json={'name':marked.name,'token':'b'*32,'revision':ready['revision'],'confirmed':True}).status_code==409
        assert marked.exists() and backup.exists()
        added=child/'new';added.write_bytes(b'new');added.chmod(0o600)
        assert client.post(endpoint,json={'name':marked.name,'token':'a'*32,'revision':ready['revision'],'confirmed':True}).status_code==409
        ready=next(row for row in client.get('/api/v1/backups/verification/leftovers').json()['items'] if row['name']==marked.name)
        assert client.post(endpoint,json={'name':marked.name,'token':'a'*32,'revision':ready['revision'],'confirmed':True}).json()=={'removed':True}
        assert not marked.exists() and unmarked.exists() and backup.read_bytes()==b'do-not-delete'
    finally:engine.dispose()


def test_cleanup_refuses_symlinks_hardlinks_and_modified_marker(tmp_path,monkeypatch):
    from newsrs import backup_verify_cleanup as cleanup
    _,engine,_,_,client,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        root=tmp_path/'backups';root.mkdir(mode=0o700)
        folder=root/'.newsrs-verify-abcdefgh';folder.mkdir(mode=0o700);cleanup.mark(folder,'b'*32)
        revision=client.get('/api/v1/backups/verification/leftovers').json()['items'][0]['revision']
        outside=tmp_path/'important';outside.write_bytes(b'untouched');outside.chmod(0o600)
        link=folder/'link';link.symlink_to(outside)
        assert client.get('/api/v1/backups/verification/leftovers').json()['items'][0]['state']=='manual'
        endpoint='/api/v1/backups/verification/leftovers/remove';body={'name':folder.name,'token':'b'*32,'revision':revision,'confirmed':True}
        assert client.post(endpoint,json=body).status_code==409 and outside.read_bytes()==b'untouched'
        link.unlink();os.link(outside,link)
        assert client.post(endpoint,json=body).status_code==409 and outside.exists()
        link.unlink();(folder/cleanup.MARKER).write_text('c'*32)
        assert client.post(endpoint,json=body).status_code==409 and folder.exists()
    finally:engine.dispose()


def test_verification_and_cleanup_use_same_cross_process_lock(tmp_path,monkeypatch):
    from uuid import uuid4
    from newsrs import backup_verify_cleanup as cleanup
    from newsrs.backup_api import verification
    _,engine,_,_,client,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        root=tmp_path/'backups';root.mkdir(mode=0o700)
        identifier=str(uuid4());create_backup(tmp_path,root/f'{identifier}.zip')
        with cleanup.operation_lock(root):
            assert client.get('/api/v1/backups/verification/leftovers').status_code==409
            assert client.post(f'/api/v1/backups/{identifier}/verify').status_code==202
            verification.thread.join(15)
            assert verification.status()['state']=='failed' and 'právě probíhá' in verification.status()['error']
            assert not list(root.glob('.newsrs-verify-*'))
        assert client.get('/api/v1/backups/verification/leftovers').json()['items']==[]
    finally:engine.dispose()


def test_crashed_verification_process_leaves_removable_marked_copy(tmp_path,monkeypatch):
    import subprocess,sys
    _,engine,_,_,client,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        root=tmp_path/'backups';root.mkdir(mode=0o700)
        script='''import os,sys,tempfile
from pathlib import Path
from newsrs.backup_verify_cleanup import operation_lock,mark
root=Path(sys.argv[1])
with operation_lock(root):
 p=Path(tempfile.mkdtemp(prefix='.newsrs-verify-',dir=root));mark(p,'d'*32)
 (p/'synthetic').write_bytes(b'private test data');(p/'synthetic').chmod(0o600)
 os._exit(0)
'''
        result=subprocess.run([sys.executable,'-c',script,str(root)],timeout=10,check=True)
        assert result.returncode==0
        rows=client.get('/api/v1/backups/verification/leftovers').json()['items']
        assert len(rows)==1 and rows[0]['state']=='ready'
        response=client.post('/api/v1/backups/verification/leftovers/remove',json={'name':rows[0]['name'],'token':rows[0]['token'],'revision':rows[0]['revision'],'confirmed':True})
        assert response.json()=={'removed':True} and not list(root.glob('.newsrs-verify-*'))
    finally:engine.dispose()


def test_cleanup_paginates_unmarked_candidates_without_deleting_them(tmp_path,monkeypatch):
    _,engine,_,_,client,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        root=tmp_path/'backups';root.mkdir(mode=0o700)
        for index in range(21):(root/f'.newsrs-verify-{index:08d}').mkdir(mode=0o700)
        first=client.get('/api/v1/backups/verification/leftovers?offset=0').json()
        second=client.get('/api/v1/backups/verification/leftovers?offset=20').json()
        assert len(first['items'])==20 and first['next_offset']==20
        assert len(second['items'])==1 and second['next_offset'] is None
        assert all(row['state']=='manual' for row in first['items']+second['items'])
        assert len(list(root.glob('.newsrs-verify-*')))==21
    finally:engine.dispose()


def test_cleanup_limits_directory_scan_without_deleting(tmp_path,monkeypatch):
    from newsrs import backup_verify_cleanup as cleanup
    _,engine,_,_,client,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        root=tmp_path/'backups';root.mkdir(mode=0o700)
        folder=root/'.newsrs-verify-12345678';folder.mkdir(mode=0o700);cleanup.mark(folder,'e'*32)
        monkeypatch.setattr(cleanup,'MAX_DIRECTORY_ENTRIES',0)
        assert client.get('/api/v1/backups/verification/leftovers').status_code==409
        assert folder.exists()
    finally:engine.dispose()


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
def test_unsupported_system_backup_list_reports_unavailable_without_creating_files(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from newsrs import backup_api
    monkeypatch.setattr(backup_api, 'sys', SimpleNamespace(platform='darwin'))
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path / 'not-created'))
    with pytest.raises(HTTPException) as error:
        backup_api.list_backups()
    assert error.value.status_code == 501
    assert error.value.detail['code'] == 'backups_unsupported'
    assert not list(tmp_path.iterdir())


def test_windows_verification_cleanup_reports_unavailable(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException, Response
    from newsrs import backup_api
    monkeypatch.setattr(backup_api, 'sys', SimpleNamespace(platform='win32'))
    with pytest.raises(HTTPException) as error:
        backup_api.verification_leftovers(Response(), 0)
    assert error.value.status_code == 501


def test_backup_space_reserve_uses_available_space(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from newsrs import backup_bundle
    monkeypatch.setattr(backup_bundle.shutil, 'disk_usage', lambda _path: SimpleNamespace(free=backup_bundle.DISK_RESERVE + 10))
    backup_bundle._require_space(tmp_path, 10)
    with pytest.raises(BackupError, match='dost místa'):
        backup_bundle._require_space(tmp_path, 11)


def test_public_restore_uses_platform_implementation(tmp_path, monkeypatch):
    from newsrs import backup_bundle
    monkeypatch.setattr(backup_bundle, '_restore_backup_impl', lambda source, destination, **kwargs: (source, destination))
    assert backup_bundle.restore_backup(tmp_path / 'archive.zip', tmp_path / 'destination') == (tmp_path / 'archive.zip', tmp_path / 'destination')


def test_public_backup_uses_platform_implementation(tmp_path, monkeypatch):
    from newsrs import backup_bundle
    monkeypatch.setattr(backup_bundle, '_create_backup_impl', lambda source, destination, **kwargs: (source, destination))
    assert backup_bundle.create_backup(tmp_path, tmp_path / 'archive.zip') == (tmp_path, tmp_path / 'archive.zip')
