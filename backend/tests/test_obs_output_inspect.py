"""The output inspector only reads a fixed set of non-secret profile fields."""
import base64
from hashlib import sha256
import json

from fastapi.testclient import TestClient
from websockets.exceptions import ConnectionClosed
from newsrs.main import app
from test_obs_status import FakeObs


class ProfileObs(FakeObs):
    def __init__(self, mode='Simple', unsupported=False, change=None):
        super().__init__()
        self.mode = mode; self.unsupported = unsupported; self.change = change
        self.parameters = {
            ('Output','Mode'): mode, ('Audio','SampleRate'): '48000', ('Audio','ChannelSetup'): 'Stereo',
            ('Stream1','EnableMultitrackVideo'): 'false', ('SimpleOutput','VBitrate'): '6000',
            ('SimpleOutput','ABitrate'): '160', ('SimpleOutput','StreamEncoder'): 'nvenc',
            ('SimpleOutput','StreamAudioEncoder'): 'aac', ('AdvOut','Encoder'): 'obs_x264',
            ('AdvOut','AudioEncoder'): 'ffmpeg_aac', ('AdvOut','TrackIndex'): '2',
            **{('AdvOut',f'Track{i}Bitrate'): str(100+i*10) for i in range(1,7)},
        }
        self.reads = 0; self.profiles = 0

    async def handler(self, ws):
        try:
            await ws.send(json.dumps({'op':0,'d':{'rpcVersion':1,'authentication':{'salt':'s','challenge':'c'}}}))
            identity=json.loads(await ws.recv())
            secret=base64.b64encode(sha256(b'test-passwords').digest()).decode()
            token=base64.b64encode(sha256((secret+'c').encode()).digest()).decode()
            if identity['d'].get('authentication') != token:
                await ws.close(code=4009); return
            await ws.send(json.dumps({'op':2,'d':{'negotiatedRpcVersion':1}}))
            async for raw in ws:
                request=json.loads(raw)['d']; name=request['requestType']; self.requests.append(name)
                if name=='GetVersion':
                    data={'availableRequests': [] if self.unsupported else ['GetProfileList','GetProfileParameter'], 'obsVersion':'33.0.1'}
                elif name=='GetProfileList':
                    self.profiles += 1
                    data={'currentProfileName': 'other' if self.change == 'profile' and self.profiles > 1 else 'test'}
                elif name=='GetProfileParameter':
                    key=(request['requestData']['parameterCategory'], request['requestData']['parameterName'])
                    self.reads += 1
                    value=self.parameters.get(key)
                    if self.change == 'value' and key == ('SimpleOutput','VBitrate') and self.reads > 8: value='9999'
                    data={'parameterValue': value, 'defaultParameterValue': None}
                else:
                    raise AssertionError('Unexpected request: '+name)
                await ws.send(json.dumps({'op':7,'d':{'requestType':name,'requestId':request['requestId'],
                    'requestStatus':{'result':True,'code':100},'responseData':data}}))
        except ConnectionClosed:
            pass


def run(obs, *, headers=None, password='test-password'):
    return TestClient(app, client=('127.0.0.1',1234)).post('/api/v1/obs/output/inspect',
        json={'port':obs.port,'password':password}, headers=headers or {})


def test_simple_reads_only_and_sanitizes_unknown_values():
    with ProfileObs() as obs:
        response=run(obs); data=response.json()
        assert response.status_code==200 and response.headers['cache-control']=='no-store'
        assert data['mode']=='simple' and data['video_kbps']==6000 and data['audio_kbps']==160
        assert data['encoder']=='nvenc' and data['video_codec']=='h264' and data['audio_codec']=='aac'
        assert data['audio_sample_rate']==48000 and data['audio_channels']==2 and data['audio_track'] is None
        assert set(obs.requests)=={'GetVersion','GetProfileList','GetProfileParameter'}
        obs.parameters[('SimpleOutput','StreamEncoder')]='test-password'
        response=run(obs)
        assert response.json()['encoder'] is None and 'test-password' not in response.text


def test_advanced_reports_unknown_video_bitrate_and_configured_track():
    with ProfileObs('Advanced') as obs:
        data=run(obs).json()
        assert data['mode']=='advanced' and data['video_kbps'] is None
        assert data['encoder']=='x264' and data['audio_track']==2 and data['audio_kbps']==120


def test_profile_or_values_changing_during_read_fail_closed():
    for change in ('profile','value'):
        with ProfileObs(change=change) as obs:
            result=run(obs)
            assert result.status_code==409 and 'změnil' in result.text
            assert 'SetProfileParameter' not in obs.requests


def test_unsupported_authentication_and_remote_forwarding():
    with ProfileObs(unsupported=True) as obs:
        assert run(obs).json()=={'supported':False}
        assert obs.requests==['GetVersion']
    with ProfileObs() as obs:
        assert run(obs,password='wrong').status_code==502
        assert run(obs,headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
        assert obs.requests==[]
