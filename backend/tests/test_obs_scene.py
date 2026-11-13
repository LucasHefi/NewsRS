"""Protocol contract against a synthetic server; never connects to real OBS."""
import asyncio
import base64
from hashlib import sha256
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from websockets.exceptions import ConnectionClosed

from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_obs_status import FakeObs


class SceneObs(FakeObs):
    def __init__(self, *, fail=None, drop=None, browser=True, vlc=False, ffmpeg=False, fail_audio=False, drop_audio=False):
        super().__init__()
        self.fail = fail; self.drop = drop; self.browser = browser; self.vlc = vlc; self.ffmpeg = ffmpeg
        self.fail_audio = fail_audio; self.drop_audio = drop_audio
        self.scenes = []; self.inputs = []; self.payloads = []
        self.profile = 'Test profile'; self.collection = 'Test collection'
        self.stream = False; self.recording = False; self.width = 1920; self.height = 1080
        self.current_scene = 'Existing scene'

    async def handler(self, ws):
        try:
            await ws.send(json.dumps({'op': 0, 'd': {'rpcVersion': 1, 'authentication': {'salt': 's', 'challenge': 'c'}}}))
            identify = json.loads(await ws.recv())
            secret = base64.b64encode(sha256(b'test-passwords').digest()).decode()
            expected = base64.b64encode(sha256((secret + 'c').encode()).digest()).decode()
            if identify['d']['authentication'] != expected:
                await ws.close(code=4009); return
            await ws.send(json.dumps({'op': 2, 'd': {'negotiatedRpcVersion': 1}}))
            async for raw in ws:
                message = json.loads(raw)['d']; name = message['requestType']; data = message.get('requestData', {})
                self.requests.append(name); self.payloads.append((name, data))
                values = {'GetInputKindList': {'inputKinds': (['browser_source'] if self.browser else []) + (['vlc_source'] if self.vlc else []) + (['ffmpeg_source'] if self.ffmpeg else [])},
                          'GetVideoSettings': {'baseWidth': self.width, 'baseHeight': self.height},
                          'GetSceneList': {'scenes': [{'sceneName': s} for s in self.scenes], 'currentProgramSceneName': self.current_scene},
                          'GetInputList': {'inputs': [{'inputName': s} for s in self.inputs]},
                          'GetProfileList': {'currentProfileName': self.profile},
                          'GetSceneCollectionList': {'currentSceneCollectionName': self.collection},
                          'GetStreamStatus': {'outputActive': self.stream},
                          'GetRecordStatus': {'outputActive': self.recording}}
                audio = name == 'CreateInput' and data.get('inputKind') in ('vlc_source', 'ffmpeg_source')
                rejected = name == self.fail or (audio and self.fail_audio)
                if name == 'CreateScene' and not rejected: self.scenes.append(data['sceneName'])
                if name == 'CreateInput' and not rejected: self.inputs.append(data['inputName'])
                if name == self.drop or (audio and self.drop_audio):
                    await ws.close(); return
                result = not rejected
                await ws.send(json.dumps({'op': 7, 'd': {'requestType': name, 'requestId': message['requestId'],
                    'requestStatus': {'result': result, 'code': 100 if result else 500, 'comment': 'private-server-detail'},
                    'responseData': values.get(name, {})}}))
        except ConnectionClosed:
            pass


def fixture(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app, client=('127.0.0.1', 12345))
    scene = client.post('/api/v1/visual/scenes', json={'name': 'Test'}).json()
    return client, scene['id']


def payload(scene, port):
    return {'port': port, 'password': 'test-password', 'visual_scene_id': scene,
            'operation_id': str(uuid4()), 'page_port': 5173, 'show_current': True}


def test_reviewed_creation_previews_without_write_and_checks_all_observed_state(tmp_path, monkeypatch):
    from newsrs.obs_scene import SceneInput, SceneObservation, create_scene
    from newsrs.obs_status import ObsProblem
    _, scene = fixture(tmp_path, monkeypatch)
    with SceneObs() as obs:
        data = SceneInput.model_validate(payload(scene, obs.port))
        preview = asyncio.run(create_scene(data, preview=True))
        assert preview['outcome'] == 'preview'
        assert not obs.scenes and not obs.inputs
        expected = SceneObservation.model_validate(preview['observation'])
        for attribute, value in [('profile', 'Changed'), ('collection', 'Changed'), ('current_scene', 'Other scene'),
                                 ('stream', True), ('recording', True), ('width', 1280), ('height', 720)]:
            original = getattr(obs, attribute)
            setattr(obs, attribute, value)
            assert asyncio.run(create_scene(data, expected=expected))['outcome'] == 'conflict'
            assert not obs.scenes and not obs.inputs
            setattr(obs, attribute, original)
        obs.stream = 'unknown'
        with pytest.raises(ObsProblem):
            asyncio.run(create_scene(data, expected=expected))
        assert not obs.scenes and not obs.inputs
        obs.stream = False
        result = asyncio.run(create_scene(data, expected=expected))
        assert result['outcome'] == 'created' and len(obs.scenes) == len(obs.inputs) == 1
        assert asyncio.run(create_scene(data, expected=expected))['outcome'] == 'already_exists'


def test_scene_creation_is_scoped_and_repeat_does_not_write_again(tmp_path, monkeypatch):
    client, scene = fixture(tmp_path, monkeypatch)
    with SceneObs() as obs:
        body = payload(scene, obs.port)
        response = client.post('/api/v1/obs/create-visual-scene', json=body)
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        result = response.json(); assert result['outcome'] == 'created'
        assert obs.scenes == [result['scene_name']] and obs.inputs == [result['input_name']]
        assert obs.requests == ['GetInputKindList', 'GetVideoSettings', 'GetSceneList', 'GetInputList', 'CreateScene', 'CreateInput']
        details = obs.payloads[-1][1]
        assert details['sceneName'] == result['scene_name'] and details['inputKind'] == 'browser_source'
        assert details['inputSettings'] == {'url': f'http://127.0.0.1:5173/?newsrs_visual_scene={scene}&now_playing=1',
                'width': 1920, 'height': 1080, 'is_local_file': False, 'reroute_audio': False, 'webpage_control_level': 0}
        assert 'test-password' not in response.text
        assert client.post('/api/v1/obs/create-visual-scene', json=body).json()['outcome'] == 'already_exists'
        assert obs.requests.count('CreateScene') == 1 and obs.requests.count('CreateInput') == 1


def test_failed_or_lost_response_reports_partial_or_uncertain_without_cleanup(tmp_path, monkeypatch):
    client, scene = fixture(tmp_path, monkeypatch)
    for options, expected in [({'fail':'CreateScene'}, 'scene_rejected'), ({'fail':'CreateInput'}, 'input_rejected'),
                              ({'drop':'CreateScene'}, 'unknown'), ({'drop':'CreateInput'}, 'unknown'),
                              ({'browser':False}, 'unsupported')]:
        with SceneObs(**options) as obs:
            response = client.post('/api/v1/obs/create-visual-scene', json=payload(scene, obs.port))
            assert response.status_code == 200 and response.json()['outcome'] == expected
            assert 'private-server-detail' not in response.text
            assert not any(name.startswith('Remove') or name.startswith('SetCurrent') for name in obs.requests)
            if expected == 'input_rejected': assert len(obs.scenes) == 1 and obs.inputs == []


def test_invalid_source_or_remote_client_cannot_touch_obs(tmp_path, monkeypatch):
    client, scene = fixture(tmp_path, monkeypatch)
    with SceneObs() as obs:
        body = payload(scene, obs.port)
        remote = TestClient(app, client=('203.0.113.8', 123))
        assert remote.post('/api/v1/obs/create-visual-scene', json=body).status_code == 403
        assert client.post('/api/v1/obs/create-visual-scene', json={**body, 'visual_scene_id': str(uuid4())}).status_code == 404
        assert client.post('/api/v1/obs/create-visual-scene', json={**body, 'extra': 'bad'}).status_code == 422
        assert client.post('/api/v1/obs/create-visual-scene', json=body, headers={'Origin':'https://example.com'}).status_code == 403
        assert obs.requests == []


def fixture_playlist_scene(tmp_path, monkeypatch):
    from test_job_queue import fixture_queue
    from test_playlist import make_track
    _, _, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    for index in range(2):
        artifact = make_track(tmp_path, queue, spec, f'obs-audio-{index}')
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        assert client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': index}).status_code == 201
    scene = client.post('/api/v1/visual/scenes', json={'name': 'Test'}).json()['id']
    local = TestClient(app, client=('127.0.0.1', 12345))
    return local, scene, client.get('/api/v1/playlist').json()


def test_optional_obs_audio_uses_disabled_vlc_snapshot_and_never_changes_existing_scene(tmp_path, monkeypatch):
    client, scene, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SceneObs(vlc=True) as obs:
        body = {**payload(scene, obs.port), 'include_playlist_audio': True}
        result = client.post('/api/v1/obs/create-visual-scene', json=body).json()
        assert result['outcome'] == 'created' and result['playlist_revision'] == playlist['revision']
        assert result['playlist_entries'] == 2 and len(obs.scenes) == 1 and len(obs.inputs) == 2
        assert obs.requests == ['GetInputKindList', 'GetVideoSettings', 'GetSceneList', 'GetInputList', 'CreateScene', 'CreateInput', 'CreateInput']
        audio = obs.payloads[-1][1]
        assert audio['inputKind'] == 'vlc_source' and audio['sceneItemEnabled'] is False
        assert audio['inputName'] == result['audio_name'] and audio['sceneName'] == result['scene_name']
        assert audio['inputSettings'] == {'playlist': [{'value': f"http://127.0.0.1:5173/api/v1/playlist/entries/{entry['id']}/audio"} for entry in playlist['entries']],
                                         'loop': False, 'shuffle': False, 'playback_behavior': 'stop_restart'}
        reordered = client.put('/api/v1/playlist/order', json={'entry_ids': [entry['id'] for entry in reversed(playlist['entries'])], 'expected_revision': playlist['revision']})
        assert reordered.status_code == 200 and reordered.json()['revision'] != playlist['revision']
        again = client.post('/api/v1/obs/create-visual-scene', json=body).json()
        assert again['outcome'] == 'already_exists' and 'playlist_revision' not in again
        assert obs.requests.count('CreateInput') == 2


def test_audio_unsupported_rejected_and_uncertain_are_distinct(tmp_path, monkeypatch):
    client, scene, _ = fixture_playlist_scene(tmp_path, monkeypatch)
    for options, expected, input_count in [({}, 'audio_unsupported', 0), ({'vlc': True, 'fail_audio': True}, 'audio_rejected', 1),
                                           ({'vlc': True, 'drop_audio': True}, 'unknown', 2)]:
        with SceneObs(**options) as obs:
            body = {**payload(scene, obs.port), 'include_playlist_audio': True}
            response = client.post('/api/v1/obs/create-visual-scene', json=body)
            assert response.status_code == 200 and response.json()['outcome'] == expected
            assert len(obs.inputs) == input_count
            if expected == 'audio_unsupported': assert not obs.scenes
            assert not any(name.startswith(('Remove', 'SetCurrent', 'Start')) for name in obs.requests)


def test_audio_rejects_empty_or_stale_playlist_before_connecting(tmp_path, monkeypatch):
    client, scene = fixture(tmp_path, monkeypatch)
    with SceneObs(vlc=True) as obs:
        body = {**payload(scene, obs.port), 'include_playlist_audio': True}
        assert client.post('/api/v1/obs/create-visual-scene', json=body).status_code == 409
        assert obs.requests == []
    (tmp_path / 'full').mkdir()
    client, scene, playlist = fixture_playlist_scene(tmp_path / 'full', monkeypatch)
    artifact = playlist['entries'][0]['artifact_id']
    assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
    with SceneObs(vlc=True) as obs:
        assert client.post('/api/v1/obs/create-visual-scene', json={**payload(scene, obs.port), 'include_playlist_audio': True}).status_code == 409
        assert obs.requests == []


def test_audio_bridge_port_is_optional_and_only_allowed_with_audio(tmp_path, monkeypatch):
    client, scene, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SceneObs(vlc=True) as obs:
        body = {**payload(scene, obs.port), 'include_playlist_audio': True, 'audio_port': 19321}
        result = client.post('/api/v1/obs/create-visual-scene', json=body)
        assert result.status_code == 200 and result.json()['outcome'] == 'created'
        visual, audio = obs.payloads[-2][1], obs.payloads[-1][1]
        assert visual['inputSettings']['url'].startswith('http://127.0.0.1:5173/')
        assert audio['inputSettings']['playlist'] == [{'value':f"http://127.0.0.1:19321/api/v1/playlist/entries/{entry['id']}/audio"} for entry in playlist['entries']]
        assert client.post('/api/v1/obs/create-visual-scene', json={**payload(scene, obs.port), 'audio_port':19321}).status_code == 422
        assert client.post('/api/v1/obs/create-visual-scene', json={**payload(scene, obs.port), 'include_playlist_audio':True, 'audio_port':0}).status_code == 422


def test_hls_scene_explicitly_creates_disabled_local_ffmpeg_source(tmp_path, monkeypatch):
    client, scene, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SceneObs(ffmpeg=True) as obs:
        body = {**payload(scene, obs.port), 'include_playlist_audio':True, 'audio_kind':'hls', 'audio_port':19321}
        result = client.post('/api/v1/obs/create-visual-scene', json=body).json()
        assert result['outcome'] == 'created' and result['playlist_revision'] == playlist['revision']
        source = obs.payloads[-1][1]
        assert source['inputKind'] == 'ffmpeg_source' and source['sceneItemEnabled'] is False
        assert source['inputSettings'] == {'is_local_file':False, 'input':'http://127.0.0.1:19321/hls/index.m3u8',
                                           'input_format':'hls', 'restart_on_activate':True, 'close_when_inactive':True}
        assert 'SetCurrentProgramScene' not in obs.requests
    with SceneObs(vlc=True) as obs:
        body = {**payload(scene, obs.port), 'include_playlist_audio':True, 'audio_kind':'hls', 'audio_port':19321}
        assert client.post('/api/v1/obs/create-visual-scene', json=body).json()['outcome'] == 'audio_unsupported'
        assert not obs.scenes
        assert client.post('/api/v1/obs/create-visual-scene', json={**body, 'audio_port':None}).status_code == 422
        assert client.post('/api/v1/obs/create-visual-scene', json={**body, 'include_playlist_audio':False}).status_code == 422


def test_live_scene_allows_empty_playlist_and_creates_disabled_local_source(tmp_path, monkeypatch):
    client, scene, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    revision = playlist['revision']
    for entry in playlist['entries']:
        result = client.post(f"/api/v1/playlist/entries/{entry['id']}/remove", json={'expected_revision':revision})
        assert result.status_code == 200
        revision = result.json()['revision']
    with SceneObs(ffmpeg=True) as obs:
        body = {**payload(scene, obs.port), 'include_playlist_audio':True, 'audio_kind':'live', 'audio_port':19321}
        result = client.post('/api/v1/obs/create-visual-scene', json=body).json()
        assert result['outcome'] == 'created' and result['playlist_entries'] == 0
        source = obs.payloads[-1][1]
        assert source['inputKind'] == 'ffmpeg_source' and source['sceneItemEnabled'] is False
        assert source['inputSettings'] == {'is_local_file':False, 'input':'http://127.0.0.1:19321/live/audio.ts',
            'input_format':'mpegts', 'ffmpeg_options':'probesize=32768 analyzeduration=0',
            'restart_on_activate':True, 'close_when_inactive':True}
        assert 'SetCurrentProgramScene' not in obs.requests


def test_live_scene_allows_invalid_items_only_when_skipping_is_enabled(tmp_path, monkeypatch):
    client, scene, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    first = playlist['entries'][0]['artifact_id']
    assert client.post(f'/api/v1/tracks/{first}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
    with SceneObs(ffmpeg=True) as obs:
        body = {**payload(scene, obs.port), 'include_playlist_audio':True, 'audio_kind':'live', 'audio_port':19321}
        assert client.post('/api/v1/obs/create-visual-scene',json=body).status_code == 409
        assert client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':True,'expected_revision':0}).status_code == 200
        assert client.post('/api/v1/obs/create-visual-scene',json=body).json()['outcome'] == 'created'
        assert client.post('/api/v1/obs/create-visual-scene',json={**body,'audio_kind':'hls'}).status_code == 409
