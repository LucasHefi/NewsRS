"""NewsRS scene and playlist source control against a fake OBS only."""
import base64
from hashlib import sha256
import json
from uuid import uuid4

from websockets.exceptions import ConnectionClosed

from newsrs.obs_scene_control import _tickets
from test_obs_scene import fixture_playlist_scene
from test_obs_status import FakeObs


class SceneControlObs(FakeObs):
    def __init__(self, *, drop=False, reject=False):
        super().__init__(); suffix=uuid4().hex
        self.scene='NewsRS scéna '+suffix; self.audio='NewsRS zvuk '+suffix
        self.scene_uuid=str(uuid4());self.input_uuid=str(uuid4());self.item_id=42
        self.current='Původní';self.collection='Testovací';self.profile='Test';self.stream=False;self.record=False
        self.enabled=False;self.kind='ffmpeg_source';self.settings={'is_local_file':False,'input':'http://127.0.0.1:19321/hls/index.m3u8','input_format':'hls'}
        self.visual_uuid=str(uuid4());self.visual_size=None;self.canvas=(1920,1080)
        self.visual_settings={'is_local_file':False,'url':f'http://127.0.0.1:12345/?newsrs_visual_scene={uuid4()}'}
        self.transform={'alignment':5,'positionX':80.0,'positionY':0.0,'rotation':0.0,'cropLeft':0,'cropRight':0,
                        'cropTop':0,'cropBottom':0,'cropToBounds':False,'boundsType':'OBS_BOUNDS_NONE','boundsAlignment':0,'boundsWidth':0.0,'boundsHeight':0.0}
        self.drop=drop;self.reject=reject;self.after_write=None

    async def handler(self,ws):
        try:
            await ws.send(json.dumps({'op':0,'d':{'rpcVersion':1,'authentication':{'salt':'s','challenge':'c'}}}))
            identify=json.loads(await ws.recv());secret=base64.b64encode(sha256(b'test-passwords').digest()).decode()
            if identify['d'].get('authentication')!=base64.b64encode(sha256((secret+'c').encode()).digest()).decode():
                await ws.close(code=4009);return
            await ws.send(json.dumps({'op':2,'d':{'negotiatedRpcVersion':1}}))
            async for raw in ws:
                request=json.loads(raw)['d']; name=request['requestType']; self.requests.append(name); result=True
                values={'GetProfileList':{'currentProfileName':self.profile},'GetSceneCollectionList':{'currentSceneCollectionName':self.collection},
                    'GetSceneList':{'currentProgramSceneName':self.current,'scenes':[{'sceneName':self.scene,'sceneUuid':self.scene_uuid}]},
                    'GetStreamStatus':{'outputActive':self.stream},'GetRecordStatus':{'outputActive':self.record},
                    'GetSceneItemList':{'sceneItems':[{'sourceName':self.audio,'sourceUuid':self.input_uuid,'sceneItemId':self.item_id,'sceneItemEnabled':self.enabled}]},
                    'GetInputSettings':{'inputKind':self.kind,'inputSettings':self.settings}}
                if self.visual_size is not None:
                    values['GetSceneItemList']['sceneItems'].append({'sourceName':'NewsRS obraz '+self.scene.removeprefix('NewsRS scéna '),'sourceUuid':self.visual_uuid,'sceneItemId':41,'sceneItemEnabled':True})
                    values['GetVideoSettings']={'baseWidth':self.canvas[0],'baseHeight':self.canvas[1]}
                    values['GetSceneItemTransform']={'sceneItemTransform':dict(self.transform)}
                    if name=='GetInputSettings' and request['requestData']['inputUuid']==self.visual_uuid:
                        values['GetInputSettings']={'inputKind':'browser_source','inputSettings':{**self.visual_settings,'width':self.visual_size[0],'height':self.visual_size[1]}}
                if name in ('SetCurrentProgramScene','SetSceneItemEnabled','SetInputSettings','SetSceneItemTransform'):
                    result=not self.reject
                    if result:
                        if name=='SetCurrentProgramScene':self.current=self.scene
                        elif name=='SetSceneItemEnabled':self.enabled=request['requestData']['sceneItemEnabled']
                        elif name=='SetSceneItemTransform':
                            assert request['requestData']['sceneItemId']==41
                            self.transform.update(request['requestData']['sceneItemTransform'])
                        else:
                            assert request['requestData']['inputUuid']==self.visual_uuid and request['requestData']['overlay'] is True
                            sizes=request['requestData']['inputSettings'];self.visual_size=(sizes['width'],sizes['height'])
                        if self.after_write:self.after_write()
                    if self.drop:await ws.close();return
                await ws.send(json.dumps({'op':7,'d':{'requestType':name,'requestId':request['requestId'],
                    'requestStatus':{'result':result,'code':100 if result else 500},'responseData':values.get(name,{})}}))
        except ConnectionClosed:pass


def data(obs,action):
    return {'port':obs.port,'password':'test-password','scene_name':obs.scene,'action':action,
            'audio_name':obs.audio,'audio_port':19321,'audio_kind':'hls'}


def preview(client,obs,action):
    result=client.post('/api/v1/obs/scene-control/preview',json=data(obs,action))
    assert result.status_code==200 and result.json()['outcome']=='preview'
    assert 'test-password' not in result.text and '127.0.0.1:19321' not in result.text
    return result.json()


def test_visual_canvas_mismatch_and_change_between_preview_and_apply(tmp_path, monkeypatch):
    client,_,_ = fixture_playlist_scene(tmp_path, monkeypatch)
    with SceneControlObs() as obs:
        obs.visual_size=(640,480);obs.canvas=(640,360)
        initial=preview(client,obs,'scene')
        assert initial['visual']=={'state':'mismatch','width':640,'height':480,'base_width':640,'base_height':360}
        obs.canvas=(640,480)
        result=client.post('/api/v1/obs/scene-control/execute',json={**data(obs,'scene'),'ticket':initial['ticket'],'confirmed':True})
        assert result.json()['outcome']=='conflict' and 'SetCurrentProgramScene' not in obs.requests
        assert preview(client,obs,'scene')['visual']['state']=='match'


def test_resize_visual_requires_verified_source_and_explicit_fresh_confirmation(tmp_path, monkeypatch):
    client,_,_ = fixture_playlist_scene(tmp_path, monkeypatch)
    with SceneControlObs() as obs:
        obs.visual_size=(640,480);obs.canvas=(640,360)
        p=preview(client,obs,'resize_visual')
        assert p['visual']['state']=='mismatch' and 'visual_binding' not in p
        obs.visual_settings['url']='http://example.org/other'
        assert execute(client,obs,'resize_visual',p).json()['outcome']=='unrecognized_visual'
        assert 'SetInputSettings' not in obs.requests
        obs.visual_settings['url']=f'http://127.0.0.1:12345/?newsrs_visual_scene={uuid4()}'
        p=preview(client,obs,'resize_visual')
        obs.visual_settings['reroute_audio']=True
        assert execute(client,obs,'resize_visual',p).json()['outcome']=='conflict'
        assert 'SetInputSettings' not in obs.requests
        p=preview(client,obs,'resize_visual')
        obs.canvas=(800,600)
        assert execute(client,obs,'resize_visual',p).json()['outcome'] == 'conflict'
        assert 'SetInputSettings' not in obs.requests
        p=preview(client,obs,'resize_visual')
        assert client.post('/api/v1/obs/scene-control/execute',json={**data(obs,'resize_visual'),'ticket':p['ticket'],'confirmed':False}).status_code==422
        assert execute(client,obs,'resize_visual',p).json()['outcome']=='changed'
        assert obs.visual_size==(800,600) and obs.current=='Původní' and not obs.enabled
        assert execute(client,obs,'resize_visual',p).status_code==409
        p=preview(client,obs,'resize_visual')
        assert execute(client,obs,'resize_visual',p).json()['outcome']=='unchanged'
        assert obs.requests.count('SetInputSettings')==1


def test_resize_visual_lost_reply_requires_manual_recheck(tmp_path, monkeypatch):
    client,_,_ = fixture_playlist_scene(tmp_path, monkeypatch)
    with SceneControlObs(drop=True) as obs:
        obs.visual_size=(640,480);obs.canvas=(640,360)
        p=preview(client,obs,'resize_visual')
        assert execute(client,obs,'resize_visual',p).json()['outcome']=='uncertain'
        assert obs.visual_size==(640,360) and obs.requests.count('SetInputSettings')==1
        assert execute(client,obs,'resize_visual',p).status_code==409


def execute(client,obs,action,p):
    return client.post('/api/v1/obs/scene-control/execute',json={**data(obs,action),'ticket':p['ticket'],'confirmed':True})


def test_scene_audio_on_and_audio_off_are_explicit_and_read_back(tmp_path,monkeypatch):
    client,_,_=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        p=preview(client,obs,'scene'); assert p['current_scene']=='Původní' and not p['audio']['enabled']
        assert execute(client,obs,'scene',p).json()['outcome']=='changed' and obs.current==obs.scene
        assert execute(client,obs,'scene',p).status_code==409
        p=preview(client,obs,'audio_on'); assert p['playlist_revision']==2
        assert execute(client,obs,'audio_on',p).json()['outcome']=='changed' and obs.enabled
        p=preview(client,obs,'audio_off')
        assert execute(client,obs,'audio_off',p).json()['outcome']=='changed' and not obs.enabled
        assert obs.requests.count('SetCurrentProgramScene')==1 and obs.requests.count('SetSceneItemEnabled')==2


def test_live_audio_control_checks_source_and_accepts_empty_playlist(tmp_path,monkeypatch):
    client,_,playlist=fixture_playlist_scene(tmp_path,monkeypatch)
    revision=playlist['revision']
    for entry in playlist['entries']:
        removed=client.post(f"/api/v1/playlist/entries/{entry['id']}/remove",json={'expected_revision':revision})
        assert removed.status_code==200
        revision=removed.json()['revision']
    with SceneControlObs() as obs:
        obs.settings={'is_local_file':False,'input':'http://127.0.0.1:19321/live/audio.ts',
                      'input_format':'mpegts','ffmpeg_options':'probesize=32768 analyzeduration=0'}
        body={**data(obs,'audio_on'),'audio_kind':'live'}
        response=client.post('/api/v1/obs/scene-control/preview',json=body)
        assert response.status_code==200 and response.json()['outcome']=='preview'
        ticket=response.json()['ticket']
        obs.settings['input']='http://127.0.0.1:19321/other'
        response=client.post('/api/v1/obs/scene-control/execute',json={**body,'ticket':ticket,'confirmed':True})
        assert response.json()['outcome'] in ('unrecognized_audio','conflict') and not obs.enabled


def test_live_control_rechecks_skip_rule_before_enabling(tmp_path,monkeypatch):
    client,_,playlist=fixture_playlist_scene(tmp_path,monkeypatch)
    first=playlist['entries'][0]['artifact_id']
    assert client.post(f'/api/v1/tracks/{first}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
    assert client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':True,'expected_revision':0}).status_code == 200
    with SceneControlObs() as obs:
        obs.settings={'is_local_file':False,'input':'http://127.0.0.1:19321/live/audio.ts',
                      'input_format':'mpegts','ffmpeg_options':'probesize=32768 analyzeduration=0'}
        body={**data(obs,'audio_on'),'audio_kind':'live'}
        preview=client.post('/api/v1/obs/scene-control/preview',json=body)
        assert preview.status_code==200 and preview.json()['outcome']=='preview'
        assert client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':False,'expected_revision':1}).status_code==200
        result=client.post('/api/v1/obs/scene-control/execute',json={**body,'ticket':preview.json()['ticket'],'confirmed':True})
        assert result.json()['outcome']=='playlist_changed' and not obs.enabled


def test_modified_obs_state_or_audio_settings_blocks_write(tmp_path,monkeypatch):
    client,_,_=fixture_playlist_scene(tmp_path,monkeypatch)
    for change in ('scene_uuid','source_uuid','item','enabled','settings','collection','stream'):
        with SceneControlObs() as obs:
            p=preview(client,obs,'audio_on')
            if change=='scene_uuid':obs.scene_uuid=str(uuid4())
            elif change=='source_uuid':obs.input_uuid=str(uuid4())
            elif change=='item':obs.item_id=99
            elif change=='enabled':obs.enabled=True
            elif change=='settings':obs.settings['extra']='changed'
            elif change=='collection':obs.collection='Jiná'
            else:obs.stream=True
            result=execute(client,obs,'audio_on',p)
            assert result.json()['outcome']=='conflict' and 'SetSceneItemEnabled' not in obs.requests


def test_changed_or_rejected_playlist_blocks_enabling_but_allows_stop(tmp_path,monkeypatch):
    client,_,playlist=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        p=preview(client,obs,'audio_on')
        ids=[entry['id'] for entry in reversed(playlist['entries'])]
        assert client.put('/api/v1/playlist/order',json={'entry_ids':ids,'expected_revision':playlist['revision']}).status_code==200
        assert execute(client,obs,'audio_on',p).json()['outcome']=='playlist_changed'
        assert 'SetSceneItemEnabled' not in obs.requests
        obs.enabled=True
        assert client.post(f"/api/v1/tracks/{playlist['entries'][0]['artifact_id']}/decisions",json={'decision':'rejected','expected_sequence':1}).status_code==201
        assert client.post('/api/v1/obs/scene-control/preview',json=data(obs,'audio_on')).status_code==409
        p=preview(client,obs,'audio_off')
        assert execute(client,obs,'audio_off',p).json()['outcome']=='changed' and not obs.enabled


def test_unrecognized_input_does_not_change_and_communication_loss_is_not_retried(tmp_path,monkeypatch):
    client,_,_=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        obs.settings['input']='http://example.invalid/other'
        assert client.post('/api/v1/obs/scene-control/preview',json=data(obs,'audio_on')).json()['outcome']=='unrecognized_audio'
        assert 'SetSceneItemEnabled' not in obs.requests
    for option in ('drop','reject'):
        with SceneControlObs(**{option:True}) as obs:
            p=preview(client,obs,'scene');r=execute(client,obs,'scene',p)
            assert r.json()['outcome']=='uncertain' and obs.requests.count('SetCurrentProgramScene')==1
            assert execute(client,obs,'scene',p).status_code==409


def test_playlist_revoked_during_write_reports_that_audio_may_have_started(tmp_path,monkeypatch):
    client,_,playlist=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        p=preview(client,obs,'audio_on')
        def revoke():
            result=client.post(f"/api/v1/tracks/{playlist['entries'][0]['artifact_id']}/decisions",json={'decision':'rejected','expected_sequence':1})
            assert result.status_code==201
        obs.after_write=revoke
        assert execute(client,obs,'audio_on',p).json()['outcome']=='playlist_changed_after'
        assert obs.enabled and obs.requests.count('SetSceneItemEnabled')==1


def test_vlc_source_must_match_approved_playlist(tmp_path,monkeypatch):
    client,_,playlist=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        obs.kind='vlc_source'
        obs.settings={'playlist':[{'value':f"http://127.0.0.1:19321/api/v1/playlist/entries/{entry['id']}/audio"} for entry in playlist['entries']],
                      'loop':False,'shuffle':False,'playback_behavior':'stop_restart'}
        body={**data(obs,'audio_on'),'audio_kind':'vlc'}
        result=client.post('/api/v1/obs/scene-control/preview',json=body)
        assert result.status_code==200 and result.json()['outcome']=='preview'
        applied=client.post('/api/v1/obs/scene-control/execute',json={**body,'ticket':result.json()['ticket'],'confirmed':True})
        assert applied.json()['outcome']=='changed' and obs.enabled
        obs.enabled=False
        obs.settings['playlist'].reverse()
        assert client.post('/api/v1/obs/scene-control/preview',json=body).json()['outcome']=='playlist_changed'


def test_confirmation_and_matching_names_are_required(tmp_path,monkeypatch):
    client,_,_=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        p=preview(client,obs,'scene');body={**data(obs,'scene'),'ticket':p['ticket'],'confirmed':False}
        assert client.post('/api/v1/obs/scene-control/execute',json=body).status_code==422
        assert client.post('/api/v1/obs/scene-control/execute',json={**body,'confirmed':True},headers={'X-Forwarded-For':'127.0.0.1'}).status_code==403
        assert client.post('/api/v1/obs/scene-control/preview',json={**data(obs,'audio_on'),'audio_name':'NewsRS zvuk '+uuid4().hex}).status_code==422
        assert 'SetCurrentProgramScene' not in obs.requests and 'SetSceneItemEnabled' not in obs.requests


def test_program_scene_with_existing_audio_requires_details_and_current_approval(tmp_path,monkeypatch):
    client,_,playlist=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        obs.enabled=True
        no_audio={**data(obs,'scene'),'audio_name':None,'audio_port':None,'audio_kind':None}
        assert client.post('/api/v1/obs/scene-control/preview',json=no_audio).json()['outcome']=='audio_details_required'
        p=preview(client,obs,'scene')
        assert p['playlist_revision']==playlist['revision']
        assert client.post(f"/api/v1/tracks/{playlist['entries'][0]['artifact_id']}/decisions",json={'decision':'rejected','expected_sequence':1}).status_code==201
        assert execute(client,obs,'scene',p).json()['outcome']=='playlist_changed'
        assert 'SetCurrentProgramScene' not in obs.requests


def test_expired_ticket_and_already_active_scene_do_not_write(tmp_path,monkeypatch):
    client,_,_=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        p=preview(client,obs,'scene');_tickets[p['ticket']]['expires']=0
        assert execute(client,obs,'scene',p).status_code==409
        obs.current=obs.scene
        p=preview(client,obs,'scene')
        assert execute(client,obs,'scene',p).json()['outcome']=='unchanged'
        assert 'SetCurrentProgramScene' not in obs.requests


def test_fit_visual_requires_matching_dimensions_and_rechecks_transform(tmp_path, monkeypatch):
    client,_,_=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs() as obs:
        obs.visual_size=(640,480);obs.canvas=(640,360)
        p=preview(client,obs,'fit_visual')
        assert execute(client,obs,'fit_visual',p).json()['outcome']=='resize_required'
        assert 'SetSceneItemTransform' not in obs.requests
        obs.visual_size=(640,360)
        obs.transform['cropLeft']=23
        p=preview(client,obs,'fit_visual');obs.transform['positionX']=81
        assert execute(client,obs,'fit_visual',p).json()['outcome']=='conflict'
        assert 'SetSceneItemTransform' not in obs.requests
        p=preview(client,obs,'fit_visual')
        assert execute(client,obs,'fit_visual',p).json()['outcome']=='changed'
        assert obs.transform['positionX']==0 and obs.transform['boundsType']=='OBS_BOUNDS_STRETCH'
        assert obs.transform['cropLeft']==0 and obs.transform['cropToBounds'] is False
        assert (obs.transform['boundsWidth'],obs.transform['boundsHeight'])==(640,360)
        assert obs.current=='Původní' and not obs.enabled
        p=preview(client,obs,'fit_visual')
        assert execute(client,obs,'fit_visual',p).json()['outcome']=='unchanged'
        assert obs.requests.count('SetSceneItemTransform')==1


def test_fit_visual_lost_reply_is_uncertain_and_not_retried(tmp_path, monkeypatch):
    client,_,_=fixture_playlist_scene(tmp_path,monkeypatch)
    with SceneControlObs(drop=True) as obs:
        obs.visual_size=(640,360);obs.canvas=(640,360)
        p=preview(client,obs,'fit_visual')
        assert execute(client,obs,'fit_visual',p).json()['outcome']=='uncertain'
        assert obs.requests.count('SetSceneItemTransform')==1
        assert execute(client,obs,'fit_visual',p).status_code==409
