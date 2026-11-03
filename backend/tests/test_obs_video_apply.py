"""Guarded OBS video changes using only a simulated local OBS server."""
import base64
from hashlib import sha256
import json

from fastapi.testclient import TestClient
from websockets.exceptions import ConnectionClosed

from newsrs.main import app
from test_obs_status import FakeObs


class FakeVideoObs(FakeObs):
    def __init__(self, *, active=False, record=False, unsupported=False, reject=False, disconnect=False, mismatch=False):
        super().__init__()
        self.active = active; self.record = record; self.unsupported = unsupported
        self.reject = reject; self.disconnect = disconnect; self.mismatch = mismatch
        self.profile = 'Testovací profil'
        self.video = {'outputWidth': 1280, 'outputHeight': 720, 'baseWidth': 1920, 'baseHeight': 1080,
                      'fpsNumerator': 30, 'fpsDenominator': 1}

    async def handler(self, ws):
        try:
            await ws.send(json.dumps({'op': 0, 'd': {'rpcVersion':1, 'authentication': {'salt':'s', 'challenge':'c'}}}))
            identity = json.loads(await ws.recv())
            secret = base64.b64encode(sha256(b'test-passwords').digest()).decode()
            token = base64.b64encode(sha256((secret+'c').encode()).digest()).decode()
            if identity['d'].get('authentication') != token:
                await ws.close(code=4009); return
            await ws.send(json.dumps({'op':2, 'd':{'negotiatedRpcVersion':1}}))
            async for raw in ws:
                request = json.loads(raw)['d']; name = request['requestType']; self.requests.append(name)
                result = True
                values = {'GetVersion':{'availableRequests': [] if self.unsupported else ['SetVideoSettings']},
                          'GetProfileList':{'currentProfileName': self.profile},
                          'GetStreamStatus':{'outputActive':self.active},
                          'GetRecordStatus':{'outputActive':self.record},
                          'GetVideoSettings':dict(self.video)}
                if name == 'SetVideoSettings':
                    result = not self.reject
                    if result:
                        self.video.update(request['requestData'])
                        if self.mismatch: self.video['outputWidth'] = 1366
                    if self.disconnect:
                        await ws.close(); return
                await ws.send(json.dumps({'op':7, 'd':{'requestType':name,'requestId':request['requestId'],
                    'requestStatus':{'result':result, 'code':100 if result else 500, 'comment':'never expose'},
                    'responseData':values.get(name,{})}}))
        except ConnectionClosed:
            pass


def preview(client, obs):
    response = client.post('/api/v1/obs/video/preview', json={'port':obs.port,'password':'test-password'})
    assert response.status_code == 200
    return response.json()


def payload(obs, state):
    return {'port':obs.port, 'password':'test-password', 'expected_profile':state['profile'], 'expected':state['video'],
            'target':{'width':1920,'height':1080,'fps_numerator':30000,'fps_denominator':1001}, 'confirmed':True}


def client():
    return TestClient(app, client=('127.0.0.1', 1234))


def test_success_checks_current_state_and_reads_back_without_touching_canvas():
    with FakeVideoObs() as obs:
        c = client(); state = preview(c, obs)
        assert state['outcome'] == 'preview' and state['video']['base_width'] == 1920
        response = c.post('/api/v1/obs/video/apply', json=payload(obs, state))
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        assert response.json()['outcome'] == 'applied'
        assert response.json()['video']['fps_denominator'] == 1001
        assert obs.video['baseWidth'] == 1920 and obs.video['baseHeight'] == 1080
        assert obs.requests.count('SetVideoSettings') == 1
        assert obs.requests[-5:] == ['GetVersion','GetProfileList','GetStreamStatus','GetRecordStatus','GetVideoSettings']
        assert 'test-password' not in response.text


def test_active_outputs_stale_state_and_unsupported_never_send_mutation():
    for change in ('stream', 'recording', 'profile', 'video', 'unsupported'):
        with FakeVideoObs() as obs:
            c=client(); state=preview(c,obs)
            if change=='stream': obs.active=True
            elif change=='recording': obs.record=True
            elif change=='profile': obs.profile='Jiný profil'
            elif change=='video': obs.video['baseWidth']=1280
            else: obs.unsupported=True
            result=c.post('/api/v1/obs/video/apply',json=payload(obs,state)).json()
            assert result['outcome'] == ('output_active' if change in ('stream','recording') else 'unsupported' if change=='unsupported' else 'conflict')
            assert 'SetVideoSettings' not in obs.requests


def test_rejection_mismatch_and_lost_response_do_not_retry():
    for flag, outcome in [('reject','rejected'),('mismatch','mismatch'),('disconnect','uncertain')]:
        with FakeVideoObs(**{flag:True}) as obs:
            c=client(); state=preview(c,obs)
            result=c.post('/api/v1/obs/video/apply',json=payload(obs,state)).json()
            assert result['outcome'] == outcome and obs.requests.count('SetVideoSettings') == 1


def test_unchanged_target_does_not_reset_video():
    with FakeVideoObs() as obs:
        c=client(); state=preview(c,obs); data=payload(obs,state)
        data['target'] = {key:state['video'][key] for key in ('width','height','fps_numerator','fps_denominator')}
        assert c.post('/api/v1/obs/video/apply',json=data).json()['outcome'] == 'unchanged'
        assert 'SetVideoSettings' not in obs.requests


def test_validation_authentication_and_origin_before_write():
    with FakeVideoObs() as obs:
        c=client(); state=preview(c,obs); data=payload(obs,state)
        assert c.post('/api/v1/obs/video/apply',json={**data,'confirmed':False}).status_code == 422
        assert c.post('/api/v1/obs/video/apply',json={**data,'target':{**data['target'],'width':7680}}).status_code == 422
        assert c.post('/api/v1/obs/video/apply',json={**data,'password':'wrong'}).status_code == 502
        assert c.post('/api/v1/obs/video/apply',json=data,headers={'Origin':'https://example.invalid'}).status_code == 403
        assert c.post('/api/v1/obs/video/apply',json=data,headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
        assert 'SetVideoSettings' not in obs.requests
