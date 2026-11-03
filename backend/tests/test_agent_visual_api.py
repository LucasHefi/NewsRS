from fastapi.testclient import TestClient

from newsrs.agent_audio_api import app as agent_app
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_visual_media import PNG, upload

VISUAL = 'v' * 43
NEWS = 'n' * 43


def auth(token): return {'Authorization': 'Bearer ' + token}


def test_scoped_visual_scene_and_current_assets(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    ordinary = TestClient(app)
    first = upload(ordinary).json()
    second = upload(ordinary, title='Druhy').json()
    scene = ordinary.post('/api/v1/visual/scenes', json={'name': 'Scéna', 'items': [
        {'asset_id': first['id'], 'duration_seconds': 8, 'fit': 'cover', 'caption': 'Test'}]}).json()
    other = ordinary.post('/api/v1/visual/scenes', json={'name': 'Jiná', 'items': [
        {'asset_id': second['id'], 'duration_seconds': 8, 'fit': 'contain', 'caption': ''}]}).json()
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_TOKEN', VISUAL)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', NEWS)
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_SCENE_ID', scene['id'])
    api = TestClient(agent_app, base_url='http://127.0.0.1:18766', client=('127.0.0.1', 1234))
    scene_url = f"/api/v1/visual/scenes/{scene['id']}"
    asset_url = f"/api/v1/visual/assets/{first['id']}/content"
    assert api.get(scene_url).status_code == 401
    assert api.get(scene_url, headers=auth(NEWS)).status_code == 403
    result = api.get(scene_url, headers=auth(VISUAL))
    assert result.status_code == 200 and result.json()['items'][0]['asset_id'] == first['id']
    assert VISUAL not in result.text and result.headers['cache-control'] == 'private, no-store'
    assert api.get(f"/api/v1/visual/scenes/{other['id']}", headers=auth(VISUAL)).status_code == 404
    assert api.get(f"/api/v1/visual/assets/{second['id']}/content", headers=auth(VISUAL)).status_code == 404
    updated = ordinary.put(scene_url, json={'name': 'S logem', 'items': [{'asset_id': first['id']}],
        'overlays': [{'asset_id': second['id'], 'width_percent': 30}], 'expected_revision': 1})
    assert updated.status_code == 200
    assert api.get(scene_url, headers=auth(VISUAL)).json()['overlays'][0]['asset_id'] == second['id']
    assert api.get(f"/api/v1/visual/assets/{second['id']}/content", headers=auth(VISUAL)).content == PNG
    assert api.get(asset_url, headers=auth(VISUAL)).content == PNG
    assert api.get(asset_url, headers={**auth(VISUAL), 'Range': 'bytes=2-6'}).content == PNG[2:7]
    head = api.head(asset_url, headers=auth(VISUAL))
    assert head.status_code == 200 and head.headers['content-length'] == str(len(PNG)) and not head.content
    assert api.get(asset_url, headers={**auth(VISUAL), 'Origin': 'https://untrusted.example'}).status_code == 403
    assert api.post(scene_url, headers=auth(VISUAL), json={}).status_code == 405
    assert api.get('/api/v1/playback/lease/current', headers=auth(VISUAL)).json() == {'reported': None}
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_NOW_PLAYING', 'wrong')
    assert api.get('/api/v1/playback/lease/current', headers=auth(VISUAL)).status_code == 503
    assert ordinary.put(scene_url, json={'name': 'Prázdná', 'items': [], 'overlays': [], 'expected_revision': 2}).status_code == 200
    assert api.get(asset_url, headers=auth(VISUAL)).status_code == 404
    assert api.get(f"/api/v1/visual/assets/{second['id']}/content", headers=auth(VISUAL)).status_code == 404
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_SCENE_ID', 'invalid')
    assert api.get(scene_url, headers=auth(VISUAL)).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_TOKEN', NEWS)
    assert api.get('/api/v1/feeds', headers=auth(NEWS)).status_code == 503


def test_now_playing_requires_explicit_opt_in(tmp_path, monkeypatch):
    from test_job_queue import fixture_queue
    from test_playlist import make_track
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'visual-now-playing')
        assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()['entries'][0]['id']
        lease = ordinary.post('/api/v1/playback/lease/acquire').json()['token']
        assert ordinary.post('/api/v1/playback/lease/heartbeat', json={'token': lease, 'entry_id': entry}).status_code == 200
        image = upload(ordinary).json()
        scene = ordinary.post('/api/v1/visual/scenes', json={'name': 'Scéna', 'items': [
            {'asset_id': image['id'], 'duration_seconds': 8, 'fit': 'cover', 'caption': ''}]}).json()
        monkeypatch.setenv('NEWSRS_AGENT_VISUAL_TOKEN', VISUAL)
        monkeypatch.setenv('NEWSRS_AGENT_VISUAL_SCENE_ID', scene['id'])
        api = TestClient(agent_app, base_url='http://127.0.0.1:18766', client=('127.0.0.1', 1234))
        endpoint = '/api/v1/playback/lease/current'
        assert api.get(endpoint, headers=auth(VISUAL)).json() == {'reported': None}
        monkeypatch.setenv('NEWSRS_AGENT_VISUAL_NOW_PLAYING', '1')
        result = api.get(endpoint, headers=auth(VISUAL))
        assert result.json()['reported']['title'] == 'Píseň'
        assert result.json()['reported']['source_title'] == 'Zdroj'
        assert VISUAL not in result.text and lease not in result.text
    finally:
        engine.dispose()
