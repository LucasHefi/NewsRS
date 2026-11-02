"""Protocol contract against a synthetic server; never connects to real OBS."""
import asyncio
import base64
from hashlib import sha256
import json
from uuid import uuid4

from fastapi.testclient import TestClient
from websockets.exceptions import ConnectionClosed

from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_obs_status import FakeObs


class SceneObs(FakeObs):
    def __init__(self, *, fail=None, drop=None, browser=True):
        super().__init__()
        self.fail = fail; self.drop = drop; self.browser = browser
        self.scenes = []; self.inputs = []; self.payloads = []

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
                values = {'GetInputKindList': {'inputKinds': ['browser_source'] if self.browser else []},
                          'GetVideoSettings': {'baseWidth': 1920, 'baseHeight': 1080},
                          'GetSceneList': {'scenes': [{'sceneName': s} for s in self.scenes]},
                          'GetInputList': {'inputs': [{'inputName': s} for s in self.inputs]}}
                if name == 'CreateScene' and name != self.fail: self.scenes.append(data['sceneName'])
                if name == 'CreateInput' and name != self.fail: self.inputs.append(data['inputName'])
                if name == self.drop:
                    await ws.close(); return
                result = name != self.fail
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
