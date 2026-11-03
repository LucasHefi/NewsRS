from concurrent.futures import ThreadPoolExecutor

from test_agent_audio_api import client, auth
from test_job_queue import fixture_queue
from test_playlist import make_track


READ = 'r' * 43
WRITE = 'w' * 43
OTHER = 'x' * 43


def test_agent_playlist_writes_are_scoped_fenced_and_limited(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', READ)
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', WRITE)
        tracks = [make_track(tmp_path, queue, spec, f'write-{i}') for i in range(3)]
        for track in tracks[:2]:
            assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        api = client(); add = '/api/v1/playlist/entries'
        data = {'artifact_id': tracks[0], 'expected_revision': 0}
        assert api.post(add, json=data).status_code == 401
        assert api.post(add, headers=auth(READ), json=data).status_code == 403
        assert api.post(add, headers=auth(OTHER), json=data).status_code == 401
        assert api.get('/api/v1/playlist', headers=auth(WRITE)).status_code == 403
        assert api.post(add, headers={**auth(WRITE), 'Origin': 'http://127.0.0.1:5173'}, json=data).status_code == 403
        assert api.post(add, headers={**auth(WRITE), 'X-Forwarded-For': '127.0.0.1'}, json=data).status_code == 403
        assert client('192.0.2.3').post(add, headers=auth(WRITE), json=data).status_code == 403
        result = api.post(add, headers=auth(WRITE), json=data)
        assert result.status_code == 200 and result.json() == {'revision': 1, 'changed': True}
        assert result.headers['cache-control'] == 'private, no-store' and WRITE not in result.text
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[1], 'expected_revision': 0}).status_code == 409
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[2], 'expected_revision': 1}).status_code == 409
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[1], 'expected_revision': 1}).json() == {'revision': 2, 'changed': True}
        entries = api.get('/api/v1/playlist', headers=auth(READ)).json()['entries']
        ids = [entry['id'] for entry in entries]
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': ids[::-1], 'expected_revision': 2}).json() == {'revision': 3, 'changed': True}
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': ids[::-1], 'expected_revision': 3}).json() == {'revision': 3, 'changed': False}
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': [ids[0], ids[0]], 'expected_revision': 3}).status_code == 409
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': ['../bad'], 'expected_revision': 3}).status_code == 422
        assert api.post(f'/api/v1/playlist/entries/{ids[0]}/remove', headers=auth(READ), json={'expected_revision': 3}).status_code == 403
        assert api.post(f'/api/v1/playlist/entries/{ids[0]}/remove', headers=auth(WRITE), json={'expected_revision': 2}).status_code == 409
        assert api.post(f'/api/v1/playlist/entries/{ids[0]}/remove', headers=auth(WRITE), json={'expected_revision': 3}).json() == {'revision': 4, 'changed': True}
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[0], 'expected_revision': True}).status_code == 422
        xml[0] = b'<rss><channel><item><guid>1</guid><title>Changed</title></item></channel></rss>'
        assert ordinary.post(f'/api/v1/feeds/{feed["id"]}/refresh').status_code == 200
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[0], 'expected_revision': 4}).status_code == 409
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', OTHER)
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[0], 'expected_revision': 4}).status_code == 401
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', READ)
        assert api.get('/api/v1/playlist', headers=auth(READ)).status_code == 503
        assert api.post(add, headers=auth(READ), json=data).status_code == 503
    finally:
        engine.dispose()


def test_competing_agent_writes_cannot_overwrite_playlist(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', WRITE)
        tracks = [make_track(tmp_path, queue, spec, f'concurrent-{i}') for i in range(2)]
        for track in tracks:
            assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        api = client()
        def add(track):
            return api.post('/api/v1/playlist/entries', headers=auth(WRITE), json={'artifact_id': track, 'expected_revision': 0}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(add, tracks)) == [200, 409]
        assert len(ordinary.get('/api/v1/playlist').json()['entries']) == 1
    finally:
        engine.dispose()
