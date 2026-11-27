from uuid import uuid4

import pytest

from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.job_queue import JobConflict
from test_job_queue import fixture_queue
from test_playlist import make_track


def test_delete_used_lyric_then_remove_track_from_playlist(tmp_path, monkeypatch):
    database, _, queue, spec, client, _, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    lyric_path = f'/api/v1/lyrics/{lyric["id"]}'
    artifact = make_track(database.parent, queue, spec, 'for-library-deletion')
    track_path = f'/api/v1/tracks/{artifact}'
    assert client.post(track_path + '/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    playlist = client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': 0}).json()
    entry = playlist['entries'][0]['id']

    assert client.request('DELETE', lyric_path, json={'expected_revision_id': str(uuid4())}).status_code == 409
    assert client.request('DELETE', lyric_path, json={'expected_revision_id': lyric['current']['id']}).status_code == 204
    assert client.get(lyric_path).status_code == 404
    assert client.get('/api/v1/lyrics?status=approved').json() == []
    assert client.get(f'/api/v1/workflow/articles/{article["id"]}/lyrics').json() == {'related_lyrics_exist': False}
    assert client.get(f'/api/v1/playlist/entries/{entry}/audio').status_code == 200
    detail = client.get(track_path + '/detail').json()
    assert detail['lyric']['body'] == lyric['current']['body']
    assert detail['lyric']['available'] is False
    with pytest.raises(JobConflict, match='již není aktuálně schválený'):
        queue.enqueue('cannot-use-deleted-lyric', spec)

    lease = client.post('/api/v1/playback/lease/acquire').json()['token']
    report = {'token': lease, 'entry_id': entry, 'play_id': str(uuid4())}
    assert client.post('/api/v1/playback/lease/heartbeat', json=report).status_code == 200
    assert client.request('DELETE', track_path, json={'expected_sequence': 1}).status_code == 409
    assert client.request('DELETE', track_path, json={'expected_sequence': 1, 'permanent': True}).status_code == 409
    assert (database.parent / 'music-artifacts' / f'{artifact}.wav').is_file()
    assert client.post('/api/v1/playback/lease/release', json={'token': lease}).status_code in (200, 204)
    assert client.request('DELETE', track_path, json={'expected_sequence': 0}).status_code == 409
    assert client.request('DELETE', track_path, json={'expected_sequence': 1}).status_code == 204
    assert client.request('DELETE', track_path, json={'expected_sequence': 1}).status_code == 204
    assert client.get('/api/v1/tracks').json() == []
    assert client.get(track_path + '/audio').status_code == 404
    assert client.get(track_path + '/detail').status_code == 404
    updated = client.get('/api/v1/playlist').json()
    assert updated['revision'] == playlist['revision'] + 1 and updated['entries'] == []
    assert (database.parent / 'music-artifacts' / f'{artifact}.wav').is_file()

    archive = tmp_path / 'archived-library.zip'
    create_backup(database.parent, archive)
    restored = tmp_path / 'restored'
    restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get('/api/v1/tracks').json() == []
    assert client.get('/api/v1/lyrics').json() == []
    assert client.get('/api/v1/playlist').json()['entries'] == []
    assert (restored / 'music-artifacts' / f'{artifact}.wav').is_file()


def test_lyric_is_protected_while_job_waits(tmp_path, monkeypatch):
    _, _, queue, spec, client, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    queue.enqueue('waiting-for-music', spec)
    response = client.request('DELETE', f'/api/v1/lyrics/{lyric["id"]}',
                              json={'expected_revision_id': lyric['current']['id']})
    assert response.status_code == 409 and 'hudební úloha' in response.json()['detail']
    assert len(client.get('/api/v1/lyrics').json()) == 1
