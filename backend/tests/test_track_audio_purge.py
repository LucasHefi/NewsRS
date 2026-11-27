from contextlib import contextmanager
import os
import zipfile

import pytest

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from test_job_queue import fixture_queue
from test_playlist import make_track


def test_purge_removes_audio_and_keeps_backups_usable(tmp_path, monkeypatch):
    database, _, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    identifier = make_track(database.parent, queue, spec, 'permanent-deletion')
    retained = make_track(database.parent, queue, spec, 'retained-audio')
    path = f'/api/v1/tracks/{identifier}'
    folder = database.parent / 'music-artifacts'
    sound = folder / f'{identifier}.wav'
    assert sound.is_file()
    assert client.request('DELETE', path, json={'expected_sequence': 0}).status_code == 204
    assert [row['id'] for row in client.get('/api/v1/tracks?deleted=true').json()] == [identifier]
    assert sound.is_file()

    deletion = {'expected_sequence': 0, 'permanent': True}
    assert client.request('DELETE', path, json=deletion).status_code == 204
    assert client.request('DELETE', path, json=deletion).status_code == 204
    assert client.get('/api/v1/tracks?deleted=true').json() == []
    assert client.get(path + '/audio').status_code == 404
    assert not sound.exists()
    assert (folder / f'{retained}.wav').is_file()

    archive = tmp_path / 'after-purge.zip'
    create_backup(database.parent, archive)
    with zipfile.ZipFile(archive) as result:
        assert f'music-artifacts/{identifier}.wav' not in result.namelist()
        assert f'music-artifacts/{retained}.wav' in result.namelist()
    restored = tmp_path / 'restored'
    restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert [row['id'] for row in client.get('/api/v1/tracks').json()] == [retained]


def test_interrupted_purge_is_retryable(tmp_path, monkeypatch):
    database, _, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    identifier = make_track(database.parent, queue, spec, 'pending-deletion')
    path = f'/api/v1/tracks/{identifier}'
    sound = database.parent / 'music-artifacts' / f'{identifier}.wav'

    @contextmanager
    def interrupt(*_):
        def remove_then_fail():
            sound.unlink()
            raise OSError('interrupted after unlink')
        yield remove_then_fail

    with monkeypatch.context() as patch:
        patch.setattr('newsrs.tracks.prepare_audio_deletion', interrupt)
        response = client.request('DELETE', path, json={'expected_sequence': 0, 'permanent': True})
        assert response.status_code == 409 and 'Smazané' in response.json()['detail']
    assert not sound.exists()
    entries = client.get('/api/v1/tracks?deleted=true').json()
    assert len(entries) == 1 and entries[0]['purge_pending'] is True
    with pytest.raises(BackupError, match='Dokončete trvalé smazání'):
        create_backup(database.parent, tmp_path / 'pending.zip')
    assert client.request('DELETE', path, json={'expected_sequence': 0, 'permanent': True}).status_code == 204
    assert client.get('/api/v1/tracks?deleted=true').json() == []


@pytest.mark.skipif(os.name == 'nt', reason='POSIX link fixtures')
def test_purge_refuses_symlinks_and_shared_inodes(tmp_path, monkeypatch):
    database, _, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    identifier = make_track(database.parent, queue, spec, 'protected-deletion')
    sound = database.parent / 'music-artifacts' / f'{identifier}.wav'
    copy = tmp_path / 'other.wav'
    os.link(sound, copy)

    def purge():
        return client.request('DELETE', f'/api/v1/tracks/{identifier}',
                              json={'expected_sequence': 0, 'permanent': True})

    assert purge().status_code == 409
    sound.unlink()
    sound.symlink_to(copy)
    assert purge().status_code == 409
    assert sound.is_symlink() and copy.is_file()
    assert [row['id'] for row in client.get('/api/v1/tracks').json()] == [identifier]
