"""Existing VST2 filter control against a synthetic OBS server."""
import base64
from hashlib import sha256
import json
from uuid import uuid4

from fastapi.testclient import TestClient
from websockets.exceptions import ConnectionClosed

from newsrs.main import app
from test_obs_status import FakeObs

SOURCE_ID = 'e34a9e48-5b82-4324-a4b9-746c3f189434'


class FakeVstObs(FakeObs):
    def __init__(self, *, disconnect=False, reject=False, mismatch=False):
        super().__init__(); self.source_id=SOURCE_ID; self.enabled=True; self.index=0
        self.stream=False; self.record=False; self.settings={'plugin_path':'/fake/compressor.so','secret':'private-state'}
        self.kind='vst_filter'; self.disconnect=disconnect; self.reject=reject; self.mismatch=mismatch; self.inputs=None

    async def handler(self, ws):
        try:
            await ws.send(json.dumps({'op':0,'d':{'rpcVersion':1,'authentication':{'salt':'s','challenge':'c'}}}))
            auth=json.loads(await ws.recv()); secret=base64.b64encode(sha256(b'test-passwords').digest()).decode()
            expected=base64.b64encode(sha256((secret+'c').encode()).digest()).decode()
            if auth['d'].get('authentication')!=expected: await ws.close(code=4009); return
            await ws.send(json.dumps({'op':2,'d':{'negotiatedRpcVersion':1}}))
            async for raw in ws:
                data=json.loads(raw)['d']; name=data['requestType']; self.requests.append(name)
                values={'GetInputList':{'inputs':self.inputs if self.inputs is not None else [{'inputName':'Test audio','inputUuid':self.source_id,'inputKind':'ffmpeg_source'}]},
                        'GetStreamStatus':{'outputActive':self.stream},'GetRecordStatus':{'outputActive':self.record},
                        'GetSourceFilterList':{'filters':[{'filterName':'Kompresor','filterKind':self.kind}]},
                        'GetSourceFilter':{'filterKind':self.kind,'filterEnabled':self.enabled,'filterIndex':self.index,'filterSettings':self.settings}}
                ok=True
                if name=='SetSourceFilterEnabled':
                    ok=not self.reject
                    if ok and not self.mismatch: self.enabled=data['requestData']['filterEnabled']
                    if self.disconnect: await ws.close(); return
                if name=='OpenInputFiltersDialog':
                    assert data['requestData']=={'inputUuid':self.source_id}
                    ok=not self.reject
                    if self.disconnect: await ws.close(); return
                await ws.send(json.dumps({'op':7,'d':{'requestType':name,'requestId':data['requestId'],
                    'requestStatus':{'result':ok,'code':100 if ok else 500,'comment':'sensitive'},'responseData':values.get(name,{})}}))
        except ConnectionClosed:
            pass


def client(): return TestClient(app,client=('127.0.0.1',1))
def inspect(c,obs):
    r=c.post('/api/v1/obs/vst/inspect',json={'port':obs.port,'password':'test-password','source_name':'Test audio'})
    assert r.status_code==200
    assert 'private-state' not in r.text and '/fake/' not in r.text and 'test-password' not in r.text
    return r.json()
def payload(obs,state):
    f=state['filters'][0]
    return {'port':obs.port,'password':'test-password','source_name':'Test audio','source_uuid':state['source_uuid'],
            'filter_name':f['name'],'expected_settings_sha256':f['settings_sha256'],'expected_index':f['index'],
            'expected_enabled':f['enabled'],'expected_stream_active':state['stream_active'],
            'expected_recording_active':state['recording_active'],'enabled':not f['enabled'],'confirmed':True}


def test_inspect_and_toggle_existing_vst_then_readback():
    with FakeVstObs() as obs:
        c=client(); state=inspect(c,obs)
        assert state['filters'][0]['plugin']=='compressor.so' and state['filters'][0]['enabled']
        r=c.post('/api/v1/obs/vst/toggle',json=payload(obs,state))
        assert r.status_code==200 and r.json()['outcome']=='changed' and r.json()['filter']['enabled'] is False
        assert 'private-state' not in r.text and r.headers['cache-control']=='no-store'
        assert obs.requests.count('SetSourceFilterEnabled')==1


def test_changed_filter_source_or_output_status_is_not_overwritten():
    for change in ('source','settings','index','enabled','stream','record'):
        with FakeVstObs() as obs:
            c=client(); state=inspect(c,obs)
            if change=='source': obs.source_id='7d9fdd79-2544-48cc-a5b9-3414fc730c44'
            elif change=='settings': obs.settings['secret']='changed'
            elif change=='index': obs.index=1
            elif change=='enabled': obs.enabled=False
            elif change=='stream': obs.stream=True
            else: obs.record=True
            assert c.post('/api/v1/obs/vst/toggle',json=payload(obs,state)).json()['outcome']=='conflict'
            assert 'SetSourceFilterEnabled' not in obs.requests


def test_write_failure_is_never_retried_and_non_vst_is_rejected():
    for flag, expected in [('disconnect','uncertain'),('reject','uncertain'),('mismatch','mismatch')]:
        with FakeVstObs(**{flag:True}) as obs:
            c=client(); state=inspect(c,obs)
            assert c.post('/api/v1/obs/vst/toggle',json=payload(obs,state)).json()['outcome']==expected
            assert obs.requests.count('SetSourceFilterEnabled')==1
    with FakeVstObs() as obs:
        c=client(); state=inspect(c,obs); obs.kind='gain_filter'
        assert c.post('/api/v1/obs/vst/toggle',json=payload(obs,state)).status_code==502
        assert 'SetSourceFilterEnabled' not in obs.requests


def test_confirmation_and_access_are_required():
    with FakeVstObs() as obs:
        c=client(); state=inspect(c,obs); data=payload(obs,state)
        assert c.post('/api/v1/obs/vst/toggle',json={**data,'confirmed':False}).status_code==422
        assert c.post('/api/v1/obs/vst/toggle',json=data,headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
        assert c.post('/api/v1/obs/vst/toggle',json=data,headers={'Origin':'https://evil.invalid'}).status_code==403
        assert 'SetSourceFilterEnabled' not in obs.requests


def test_filter_without_plugin_is_visible_but_cannot_be_toggled():
    with FakeVstObs() as obs:
        obs.settings={'plugin_path':''}
        c=client(); state=inspect(c,obs)
        assert state['filters'][0]['plugin'] is None
        assert c.post('/api/v1/obs/vst/toggle',json=payload(obs,state)).json()['outcome']=='unsupported'
        assert 'SetSourceFilterEnabled' not in obs.requests


def test_open_filters_uses_verified_source_and_is_not_retried():
    for flags, expected in [({}, 'requested'), ({'reject':True}, 'uncertain'), ({'disconnect':True}, 'uncertain')]:
        with FakeVstObs(**flags) as obs:
            c=client(); state=inspect(c,obs)
            data={'port':obs.port,'password':'test-password','source_name':'Test audio','source_uuid':state['source_uuid'],'confirmed':True}
            response=c.post('/api/v1/obs/vst/open-filters',json=data)
            assert response.status_code==200 and response.json()=={'outcome':expected}
            assert response.headers['cache-control']=='no-store' and 'test-password' not in response.text
            assert obs.requests.count('OpenInputFiltersDialog')==1
            assert 'SetSourceFilterEnabled' not in obs.requests


def test_open_filters_rejects_stale_source_or_missing_confirmation():
    with FakeVstObs() as obs:
        c=client(); state=inspect(c,obs)
        data={'port':obs.port,'password':'test-password','source_name':'Test audio','source_uuid':state['source_uuid'],'confirmed':True}
        assert c.post('/api/v1/obs/vst/open-filters',json={**data,'confirmed':False}).status_code==422
        assert c.post('/api/v1/obs/vst/open-filters',json=data,headers={'Origin':'https://evil.invalid'}).status_code==403
        assert c.post('/api/v1/obs/vst/open-filters',json=data,headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
        obs.source_id='7d9fdd79-2544-48cc-a5b9-3414fc730c44'
        assert c.post('/api/v1/obs/vst/open-filters',json=data).json()=={'outcome':'conflict'}
        assert 'OpenInputFiltersDialog' not in obs.requests


def test_sources_are_read_only_and_selected_identity_must_still_match():
    with FakeVstObs() as obs:
        c=client(); response=c.post('/api/v1/obs/vst/sources',json={'port':obs.port,'password':'test-password'})
        assert response.status_code==200 and response.headers['cache-control']=='no-store'
        assert response.json()=={'sources':[{'source_name':'Test audio','source_uuid':SOURCE_ID,'input_kind':'ffmpeg_source'}], 'truncated':False}
        assert obs.requests==['GetInputList'] and 'test-password' not in response.text
        body={'port':obs.port,'password':'test-password','source_name':'Test audio','expected_source_uuid':SOURCE_ID}
        assert c.post('/api/v1/obs/vst/inspect',json=body).json()['source_uuid']==SOURCE_ID
        obs.source_id=str(uuid4()); obs.requests.clear()
        conflict=c.post('/api/v1/obs/vst/inspect',json=body)
        assert conflict.status_code==409 and conflict.headers['cache-control']=='no-store' and 'změnil' in conflict.text
        assert obs.requests==['GetInputList']


def test_sources_reject_malformed_duplicates_and_allow_local_access_only():
    with FakeVstObs() as obs:
        c=client(); body={'port':obs.port,'password':'test-password'}
        assert c.post('/api/v1/obs/vst/sources',json=body,headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
        assert c.post('/api/v1/obs/vst/sources',json=body,headers={'Origin':'https://evil.invalid'}).status_code==403
        assert c.post('/api/v1/obs/vst/sources',json={**body,'password':'wrong'}).status_code==502
        row={'inputName':'Test audio','inputUuid':SOURCE_ID,'inputKind':'ffmpeg_source','secret':'private-state'}
        for rows in ([row,row], [{**row,'inputUuid':'not-a-uuid'}]):
            obs.inputs=rows
            response=c.post('/api/v1/obs/vst/sources',json=body)
            assert response.status_code==502 and 'private-state' not in response.text
        obs.inputs=[{**row,'inputName':f'Source {i:04}','inputUuid':str(uuid4())} for i in range(501)]
        response=c.post('/api/v1/obs/vst/sources',json=body)
        assert response.status_code==200 and response.json()['truncated'] is True and len(response.json()['sources'])==500
        assert 'private-state' not in response.text
