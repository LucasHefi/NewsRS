"""OBS sync contract against an in-process fake; no real OBS is touched."""
import base64
from hashlib import sha256
import json
from uuid import uuid4

from websockets.exceptions import ConnectionClosed

from test_obs_scene import fixture_playlist_scene, payload
from test_obs_status import FakeObs


class SyncObs(FakeObs):
    def __init__(self, playlist, *, audio_port=19321):
        super().__init__()
        self.name = 'NewsRS zvuk ' + uuid4().hex
        self.input_uuid = str(uuid4())
        self.exists = True
        self.scenes = []
        self.browser_inputs = []
        self.settings = {'playlist': [{'value': f"http://127.0.0.1:{audio_port}/api/v1/playlist/entries/{e['id']}/audio"} for e in playlist['entries']],
                         'loop': False, 'shuffle': False, 'playback_behavior': 'stop_restart'}
        self.showing = self.active = False
        self.media_state = 'OBS_MEDIA_STATE_STOPPED'
        self.kind = 'vlc_source'
        self.drop_write = self.reject_write = False
        self.reject_read_after_write = False
        self.before_media_response = None
        self.writes = []

    async def handler(self, ws):
        try:
            await ws.send(json.dumps({'op':0,'d':{'rpcVersion':1,'authentication':{'salt':'s','challenge':'c'}}}))
            identify = json.loads(await ws.recv())
            secret = base64.b64encode(sha256(b'test-passwords').digest()).decode()
            expected = base64.b64encode(sha256((secret + 'c').encode()).digest()).decode()
            if identify['d']['authentication'] != expected:
                await ws.close(code=4009); return
            await ws.send(json.dumps({'op':2,'d':{'negotiatedRpcVersion':1}}))
            async for raw in ws:
                message = json.loads(raw)['d']; name = message['requestType']; data = message.get('requestData', {})
                self.requests.append(name)
                if name == 'GetInputKindList': value = {'inputKinds':['browser_source','vlc_source']}
                elif name == 'GetVideoSettings': value = {'baseWidth':1920, 'baseHeight':1080}
                elif name == 'GetSceneList': value = {'scenes':[{'sceneName':scene} for scene in self.scenes]}
                elif name == 'GetInputList':
                    value = {'inputs':([{'inputName': self.name, 'inputUuid':self.input_uuid,'inputKind':self.kind}] if self.exists else [])
                                      + [{'inputName': name} for name in self.browser_inputs]}
                elif name == 'CreateScene': self.scenes.append(data['sceneName']); value = {}
                elif name == 'CreateInput':
                    if data['inputKind'] == 'vlc_source':
                        self.name = data['inputName']; self.settings = data['inputSettings']; self.exists = True
                    else: self.browser_inputs.append(data['inputName'])
                    value = {}
                elif name == 'GetInputSettings': value = {'inputKind':self.kind, 'inputSettings':self.settings}
                elif name == 'GetSourceActive': value = {'videoActive':self.active, 'videoShowing':self.showing}
                elif name == 'GetMediaInputStatus':
                    if self.before_media_response:
                        callback, self.before_media_response = self.before_media_response, None
                        callback()
                    value = {'mediaState':self.media_state}
                elif name == 'SetInputSettings':
                    self.writes.append(data)
                    if not self.reject_write: self.settings.update(data['inputSettings'])
                    if self.drop_write: await ws.close(); return
                    value = {}
                else: raise AssertionError(name)
                accepted = not ((name == 'SetInputSettings' and self.reject_write)
                                or (name == 'GetInputSettings' and self.reject_read_after_write and self.writes))
                await ws.send(json.dumps({'op':7,'d':{'requestType':name,'requestId':message['requestId'],
                    'requestStatus':{'result':accepted,'code':100 if accepted else 500}, 'responseData':value}}))
        except ConnectionClosed:
            pass


def inspect(client, obs, **changes):
    request = {'port':obs.port, 'password':'test-password', 'input_name':obs.name, 'audio_port':19321, 'phase':'inspect', **changes}
    return client.post('/api/v1/obs/sync-playlist', json=request)


def apply(client, obs, evidence, **changes):
    request = {'port':obs.port, 'password':'test-password', 'input_name':obs.name, 'audio_port':19321, 'phase':'apply',
               'expected_input_uuid':evidence['input_uuid'], 'expected_settings_hash':evidence['settings_hash'],
               'expected_playlist_revision':evidence['playlist_revision'], **changes}
    return client.post('/api/v1/obs/sync-playlist', json=request)


def test_inspect_then_apply_updated_playlist_to_stopped_source(tmp_path, monkeypatch):
    client, _, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        reversed_ids = [entry['id'] for entry in reversed(playlist['entries'])]
        assert client.put('/api/v1/playlist/order', json={'entry_ids': reversed_ids, 'expected_revision':playlist['revision']}).status_code == 200
        response = inspect(client, obs)
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        evidence = response.json()
        assert evidence['outcome'] == 'ready' and evidence['previous_count'] == evidence['new_count'] == 2
        assert not obs.writes and 'test-password' not in response.text
        response = apply(client, obs, evidence)
        assert response.json()['outcome'] == 'applied'
        assert [item['value'].split('/')[-2] for item in obs.settings['playlist']] == reversed_ids
        assert obs.settings['loop'] is False and obs.settings['shuffle'] is False
        assert len(obs.writes) == 1 and obs.writes[0]['inputUuid'] == obs.input_uuid and obs.writes[0]['overlay'] is True


def test_created_scene_audio_can_be_refreshed_after_reordering(tmp_path, monkeypatch):
    client, scene, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        obs.exists = False
        created = client.post('/api/v1/obs/create-visual-scene',
            json={**payload(scene, obs.port), 'include_playlist_audio':True, 'audio_port':19321}).json()
        assert created['outcome'] == 'created' and created['audio_name'] == obs.name
        ids = [entry['id'] for entry in reversed(playlist['entries'])]
        assert client.put('/api/v1/playlist/order', json={'entry_ids': ids, 'expected_revision':playlist['revision']}).status_code == 200
        evidence = inspect(client, obs).json()
        assert evidence['outcome'] == 'ready'
        assert apply(client, obs, evidence).json()['outcome'] == 'applied'
        assert [entry['value'].split('/')[-2] for entry in obs.settings['playlist']] == ids


def test_changed_playlist_settings_or_active_source_cannot_be_written(tmp_path, monkeypatch):
    client, _, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        evidence = inspect(client, obs).json()
        obs.settings['loop'] = True
        assert apply(client, obs, evidence).json()['outcome'] == 'changed'
        obs.settings['loop'] = False
        obs.media_state = 'OBS_MEDIA_STATE_PLAYING'
        assert apply(client, obs, evidence).json()['outcome'] == 'active'
        obs.media_state = 'OBS_MEDIA_STATE_STOPPED'; obs.showing = True
        assert apply(client, obs, evidence).json()['outcome'] == 'active'
        obs.showing = False
        ids = [entry['id'] for entry in reversed(playlist['entries'])]
        client.put('/api/v1/playlist/order', json={'entry_ids':ids,'expected_revision':playlist['revision']})
        assert apply(client, obs, evidence).json()['outcome'] == 'changed'
        assert not obs.writes


def test_unrecognized_or_replaced_source_never_written(tmp_path, monkeypatch):
    client, _, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        evidence = inspect(client, obs).json()
        obs.input_uuid = str(uuid4())
        assert apply(client, obs, evidence).json()['outcome'] == 'changed'
        obs.input_uuid = evidence['input_uuid']
        obs.settings['playlist'][0]['value'] = 'file:///home/user/private.wav'
        assert inspect(client, obs).json()['outcome'] == 'unrecognized_settings'
        assert not obs.writes
        assert inspect(client, obs, input_name='Unrelated source').status_code == 422
        assert client.post('/api/v1/obs/sync-playlist', json={'phase':'apply'}).status_code == 422


def test_lost_write_response_is_unknown_and_never_retried(tmp_path, monkeypatch):
    client, _, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        evidence = inspect(client, obs).json(); obs.drop_write = True
        assert apply(client, obs, evidence).json()['outcome'] == 'unknown'
        assert len(obs.writes) == 1


def test_playlist_rechecked_immediately_before_write(tmp_path, monkeypatch):
    client, _, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        evidence = inspect(client, obs).json()
        def reorder_during_check():
            ids = [entry['id'] for entry in reversed(playlist['entries'])]
            result = client.put('/api/v1/playlist/order', json={'entry_ids':ids, 'expected_revision':playlist['revision']})
            assert result.status_code == 200
        obs.before_media_response = reorder_during_check
        assert apply(client, obs, evidence).json()['outcome'] == 'changed'
        assert not obs.writes


def test_rejection_and_nonlocal_request_do_not_modify_source(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from newsrs.main import app
    client, _, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        evidence = inspect(client, obs).json()
        obs.reject_write = True
        assert apply(client, obs, evidence).json()['outcome'] == 'rejected'
        assert len(obs.writes) == 1
        remote = TestClient(app, client=('192.0.2.10', 1234))
        assert inspect(remote, obs).status_code == 403
        assert len(obs.writes) == 1


def test_lost_readback_is_unknown_even_after_successful_write(tmp_path, monkeypatch):
    client, _, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        evidence = inspect(client, obs).json()
        obs.reject_read_after_write = True
        assert apply(client, obs, evidence).json()['outcome'] == 'unknown'
        assert len(obs.writes) == 1


def test_inspection_never_returns_unrelated_input_settings(tmp_path, monkeypatch):
    client, _, playlist = fixture_playlist_scene(tmp_path, monkeypatch)
    with SyncObs(playlist) as obs:
        obs.settings['private_setting'] = 'do-not-disclose'
        response = inspect(client, obs)
        assert response.json()['outcome'] == 'ready'
        assert 'do-not-disclose' not in response.text
