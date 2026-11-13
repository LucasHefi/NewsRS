import sqlite3

from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue
from test_playlist import make_track

PLAYLIST = 'p' * 43
PLAYBACK_READ = 'F' * 43
PLAYBACK = 'G' * 43


def test_playlist_playback_read_scope_and_staleness(tmp_path, monkeypatch):
    database, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_READ_TOKEN', PLAYBACK_READ)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_TOKEN', PLAYBACK)
    api = client()
    try:
        artifact = make_track(tmp_path, queue, spec, 'playback-status')
        assert ordinary.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision':'approved', 'expected_sequence':0}).status_code == 201
        entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id':artifact, 'expected_revision':0}).json()['entries'][0]['id']
        url = '/api/v1/playback/status'
        assert api.get(url).status_code == 401
        assert api.get(url, headers=auth(PLAYLIST)).status_code == 403
        assert api.get(url, headers=auth(PLAYBACK)).status_code == 403
        assert api.get('/api/v1/playlist/rules', headers=auth(PLAYBACK_READ)).status_code == 403
        result = api.get(url, headers=auth(PLAYBACK_READ))
        assert result.json() == {'reported':None} and result.headers['cache-control'] == 'private, no-store'
        lease = ordinary.post('/api/v1/playback/lease/acquire').json()['token']
        assert ordinary.post('/api/v1/playback/lease/heartbeat', json={'token':lease,'entry_id':entry}).status_code == 200
        assert api.get(url, headers=auth(PLAYBACK_READ)).json()['reported']['entry_id'] == entry
        with sqlite3.connect(database) as db:
            db.execute('UPDATE playlist_playback_lease SET reported_at = reported_at - 10')
        assert api.get(url, headers=auth(PLAYBACK_READ)).json() == {'reported':None}
        assert ordinary.post('/api/v1/playback/lease/release', json={'token':lease}).json()['released']
    finally:
        engine.dispose()
