"""Explicit stream commands tested against a synthetic OBS websocket only."""
import base64
from hashlib import sha256
import json

import pytest

from fastapi.testclient import TestClient
from websockets.exceptions import ConnectionClosed

from newsrs.main import app
from newsrs.obs_stream_control import _tickets
from test_obs_status import FakeObs


class FakeStreamObs(FakeObs):
    def __init__(self, *, active=False, disconnect=False, reject=False, pending=False):
        super().__init__(); self.active=active; self.disconnect=disconnect; self.reject=reject; self.pending=pending
        self.reconnecting=False; self.profile='Test'; self.collection='Test collection'; self.scene='Synthetic'; self.duration=1000 if active else 0; self.bytes=5000 if active else 0
        self.service_supported=True; self.service={'streamServiceType':'rtmp_custom', 'streamServiceSettings':{'server':'rtmp://synthetic.invalid/live', 'key':'private-test-stream-key', 'nested':{'account':'private-test-account'}}}

    async def handler(self, ws):
        try:
            await ws.send(json.dumps({'op':0,'d':{'rpcVersion':1,'authentication':{'salt':'s','challenge':'c'}}}))
            data=json.loads(await ws.recv()); secret=base64.b64encode(sha256(b'test-passwords').digest()).decode()
            expected=base64.b64encode(sha256((secret+'c').encode()).digest()).decode()
            if data['d'].get('authentication')!=expected: await ws.close(code=4009); return
            await ws.send(json.dumps({'op':2,'d':{'negotiatedRpcVersion':1}}))
            async for raw in ws:
                request=json.loads(raw)['d']; name=request['requestType']; self.requests.append(name)
                values={'GetVersion':{'availableRequests':['StartStream','StopStream'] + (['GetStreamServiceSettings'] if self.service_supported else [])},
                        'GetStreamServiceSettings':self.service,
                        'GetProfileList':{'currentProfileName':self.profile},
                        'GetSceneCollectionList':{'currentSceneCollectionName':self.collection},
                        'GetSceneList':{'currentProgramSceneName':self.scene},
                        'GetStreamStatus':{'outputActive':self.active,'outputReconnecting':self.reconnecting,
                                           'outputDuration':self.duration,'outputBytes':self.bytes,'streamKey':'never-expose'}}
                ok=True
                if name in ('StartStream','StopStream'):
                    ok=not self.reject
                    if ok and not self.pending: self.active=(name=='StartStream')
                    if self.disconnect: await ws.close(); return
                await ws.send(json.dumps({'op':7,'d':{'requestType':name,'requestId':request['requestId'],
                    'requestStatus':{'result':ok,'code':100 if ok else 500,'comment':'sensitive'},'responseData':values.get(name,{})}}))
        except ConnectionClosed: pass


def client(): return TestClient(app,client=('127.0.0.1',1))
def preview(c,obs,action):
    r=c.post('/api/v1/obs/stream-control/preview',json={'port':obs.port,'password':'test-password','action':action})
    assert r.status_code==200 and 'test-password' not in r.text and 'never-expose' not in r.text
    return r.json()
def payload(obs,state,action):
    return {'port':obs.port,'password':'test-password','action':action,'ticket':state['ticket'],'confirmed':True}


def test_start_and_stop_require_separate_one_time_preview_and_report_only_obs_state():
    with FakeStreamObs() as obs:
        c=client(); start=preview(c,obs,'start')
        assert start['active'] is False and start['scene']=='Synthetic'
        r=c.post('/api/v1/obs/stream-control/execute',json=payload(obs,start,'start'))
        assert r.status_code==200 and r.json()['outcome']=='observed' and r.json()['status']['active'] is True
        assert r.headers['cache-control']=='no-store' and 'never-expose' not in r.text
        assert c.post('/api/v1/obs/stream-control/execute',json=payload(obs,start,'start')).status_code==409
        stop=preview(c,obs,'stop')
        assert c.post('/api/v1/obs/stream-control/execute',json=payload(obs,stop,'stop')).json()['outcome']=='observed'
        assert obs.requests.count('StartStream')==1 and obs.requests.count('StopStream')==1 and 'ToggleStream' not in obs.requests


def test_status_scene_profile_or_stream_reset_invalidates_preview():
    for change in ('profile','collection','scene','active','reconnect','duration','bytes'):
        with FakeStreamObs(active=True) as obs:
            c=client(); state=preview(c,obs,'stop')
            if change=='profile': obs.profile='Other'
            elif change=='collection': obs.collection='Other'
            elif change=='scene': obs.scene='Other'
            elif change=='active': obs.active=False
            elif change=='reconnect': obs.reconnecting=True
            elif change=='duration': obs.duration=1
            else: obs.bytes=1
            result=c.post('/api/v1/obs/stream-control/execute',json=payload(obs,state,'stop'))
            assert result.json()['outcome']=='conflict' and 'StopStream' not in obs.requests


def test_wrong_action_reused_expired_and_unconfirmed_do_not_send():
    with FakeStreamObs() as obs:
        c=client(); state=preview(c,obs,'start'); data=payload(obs,state,'start')
        assert c.post('/api/v1/obs/stream-control/execute',json={**data,'confirmed':False}).status_code==422
        _tickets[state['ticket']]['expires']=0
        assert c.post('/api/v1/obs/stream-control/execute',json=data).status_code==409
        state=preview(c,obs,'start'); data=payload(obs,state,'start')
        assert c.post('/api/v1/obs/stream-control/execute',json={**data,'action':'stop'}).status_code==409
        assert c.post('/api/v1/obs/stream-control/execute',json=data).status_code==409
        assert 'StartStream' not in obs.requests and 'StopStream' not in obs.requests


def test_ticket_expiring_during_recheck_is_not_used(monkeypatch):
    moments=iter([0,10,61])
    monkeypatch.setattr('newsrs.obs_stream_control._now', lambda: next(moments))
    with FakeStreamObs() as obs:
        c=client(); state=preview(c,obs,'start'); data=payload(obs,state,'start')
        assert c.post('/api/v1/obs/stream-control/execute',json=data).json()['outcome']=='expired'
        assert 'StartStream' not in obs.requests


def test_disconnected_or_rejected_after_send_is_uncertain_and_not_retried():
    for flag in ('disconnect','reject'):
        with FakeStreamObs(**{flag:True}) as obs:
            c=client(); state=preview(c,obs,'start'); data=payload(obs,state,'start')
            assert c.post('/api/v1/obs/stream-control/execute',json=data).json()['outcome']=='uncertain'
            assert c.post('/api/v1/obs/stream-control/execute',json=data).status_code==409
            assert obs.requests.count('StartStream')==1


def test_accepted_start_without_active_output_stays_pending():
    with FakeStreamObs(pending=True) as obs:
        c=client(); state=preview(c,obs,'start')
        result=c.post('/api/v1/obs/stream-control/execute',json=payload(obs,state,'start')).json()
        assert result['outcome']=='pending' and result['status']['active'] is False
        assert obs.requests.count('StartStream')==1


def test_wrong_credentials_origin_and_ineligible_state_do_not_send():
    with FakeStreamObs(active=True) as obs:
        c=client(); state=preview(c,obs,'start'); assert 'ticket' not in state
        assert state['destination_checked'] is None and 'GetStreamServiceSettings' not in obs.requests
        assert c.post('/api/v1/obs/stream-control/preview',json={'port':obs.port,'password':'bad','action':'start'}).status_code==502
        assert c.post('/api/v1/obs/stream-control/preview',json={'port':obs.port,'password':'test-password','action':'stop'},headers={'Origin':'https://evil.invalid'}).status_code==403
        assert c.post('/api/v1/obs/stream-control/preview',json={'port':obs.port,'password':'test-password','action':'stop'},headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
        assert 'StartStream' not in obs.requests and 'StopStream' not in obs.requests


@pytest.mark.parametrize('field', ['server', 'key', 'account', 'service_type', 'extra'])
def test_changed_destination_invalidates_start_without_leaking_settings(field):
    with FakeStreamObs() as obs:
        c=client(); state=preview(c,obs,'start')
        assert state['destination_checked'] is True and state.get('ticket')
        assert all(value not in repr(state) and value not in repr(_tickets)
                   for value in ('private-test-stream-key', 'private-test-account', 'synthetic.invalid'))
        if field=='server': obs.service['streamServiceSettings']['server']='rtmp://different.invalid/live'
        elif field=='key': obs.service['streamServiceSettings']['key']='other-secret-key'
        elif field=='account': obs.service['streamServiceSettings']['nested']['account']='other-account'
        elif field=='service_type': obs.service['streamServiceType']='rtmp_common'
        else: obs.service['streamServiceSettings']['new_option']={'value':'changed'}
        result=c.post('/api/v1/obs/stream-control/execute',json=payload(obs,state,'start'))
        assert result.status_code==200 and result.json()['outcome']=='conflict'
        assert all(secret not in result.text for secret in ('private-test-stream-key','other-secret-key','private-test-account','other-account'))
        assert 'StartStream' not in obs.requests


def test_destination_key_order_does_not_change_fingerprint():
    with FakeStreamObs() as obs:
        c=client(); state=preview(c,obs,'start')
        obs.service={'streamServiceSettings':{'nested':{'account':'private-test-account'}, 'key':'private-test-stream-key',
                         'server':'rtmp://synthetic.invalid/live'}, 'streamServiceType':'rtmp_custom'}
        assert c.post('/api/v1/obs/stream-control/execute',json=payload(obs,state,'start')).json()['outcome']=='observed'
        assert obs.requests.count('StartStream')==1


def test_missing_destination_capability_blocks_start_but_does_not_block_stop():
    with FakeStreamObs() as obs:
        obs.service_supported=False
        c=client(); state=preview(c,obs,'start')
        assert state['supported'] is True and state['destination_checked'] is False and 'ticket' not in state
        assert 'GetStreamServiceSettings' not in obs.requests and 'StartStream' not in obs.requests
        obs.active=True; obs.duration=1000; obs.bytes=5000
        state=preview(c,obs,'stop')
        assert state['destination_checked'] is None and state.get('ticket')
        assert c.post('/api/v1/obs/stream-control/execute',json=payload(obs,state,'stop')).json()['outcome']=='observed'
        assert obs.requests.count('StopStream')==1 and 'GetStreamServiceSettings' not in obs.requests


def test_lost_destination_capability_or_malformed_service_cannot_start():
    with FakeStreamObs() as obs:
        c=client(); state=preview(c,obs,'start'); obs.service_supported=False
        assert c.post('/api/v1/obs/stream-control/execute',json=payload(obs,state,'start')).json()['outcome']=='conflict'
        assert 'StartStream' not in obs.requests
    for value in (None, {'streamServiceType':'rtmp_custom','streamServiceSettings':None},
                  {'streamServiceType':'','streamServiceSettings':{'key':'secret'}},
                  {'streamServiceType':'rtmp_custom','streamServiceSettings':{'key':'secret', 'float':float('nan')}}):
        with FakeStreamObs() as obs:
            obs.service=value
            response=client().post('/api/v1/obs/stream-control/preview',json={'port':obs.port,'password':'test-password','action':'start'})
            assert response.status_code==502 and 'secret' not in response.text and 'StartStream' not in obs.requests
