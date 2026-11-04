"""Read and identity-check VST2 sources in a disposable real OBS instance."""
import sys
import obs_runtime_isolation as isolation

isolation.NEWSRS_EXPERIMENT = r'''
import asyncio,json,sys,wave
from pathlib import Path
from uuid import uuid4
sys.path[:0]=['/work/backend','/work/packages']
from fastapi.testclient import TestClient
from websockets.asyncio.client import connect
from newsrs.obs_status import _receive,_send,_token
from newsrs.main import app
from newsrs import obs_vst
config=json.loads(sys.stdin.readline())
async def main():
 with wave.open('/work/home/synthetic.wav','wb') as output:
  output.setnchannels(2);output.setsampwidth(2);output.setframerate(48000);output.writeframes(bytes(48000*4))
 async with connect('ws://127.0.0.1:'+str(config['port']),proxy=None) as ws:
  hello=await _receive(ws);auth=hello['d']['authentication']
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(config['password'],auth['salt'],auth['challenge']),'eventSubscriptions':0}})
  assert (await _receive(ws))['op']==2
  async def call(kind,payload=None):
   req={'requestType':kind,'requestId':str(uuid4())}
   if payload is not None:req['requestData']=payload
   await _send(ws,{'op':6,'d':req});reply=await _receive(ws)
   assert reply['op']==7 and reply['d']['requestId']==req['requestId'] and reply['d']['requestStatus']['result'] is True
   return reply['d'].get('responseData',{})
  scene=(await call('GetCurrentProgramScene'))['currentProgramSceneName']
  created=await call('CreateInput',{'sceneName':scene,'inputName':'NewsRS synthetic audio','inputKind':'ffmpeg_source',
    'inputSettings':{'is_local_file':True,'local_file':'/work/home/synthetic.wav','looping':True},'sceneItemEnabled':False})
  await call('CreateInput',{'sceneName':scene,'inputName':'NewsRS synthetic image','inputKind':'color_source_v3',
    'inputSettings':{'color':4294901760},'sceneItemEnabled':False})
  await call('CreateSourceFilter',{'sourceName':'NewsRS synthetic audio','filterName':'NewsRS synthetic compressor',
    'filterKind':'vst_filter','filterSettings':{'plugin_path':'/work/vst/compressor-stereo.so'}})
  ident=created['inputUuid']; calls=[]; original=obs_vst._call
  async def audit(socket,name,payload=None):
   calls.append(name);return await original(socket,name,payload)
  obs_vst._call=audit
  c=TestClient(app,client=('127.0.0.1',1234));credentials={'port':config['port'],'password':config['password']}
  response=c.post('/api/v1/obs/vst/sources',json=credentials)
  assert response.status_code==200 and response.headers['cache-control']=='no-store'
  sources=response.json()['sources'];audio=next(x for x in sources if x['source_name']=='NewsRS synthetic audio')
  assert audio['source_uuid']==ident and any(x['source_name']=='NewsRS synthetic image' for x in sources)
  listing_calls=list(calls);calls.clear()
  result=c.post('/api/v1/obs/vst/inspect',json={**credentials,'source_name':audio['source_name'],'expected_source_uuid':ident})
  assert result.status_code==200 and result.json()['source_uuid']==ident
  assert result.json()['filters'][0]['plugin']=='compressor-stereo.so'
  bad=c.post('/api/v1/obs/vst/inspect',json={**credentials,'source_name':audio['source_name'],'expected_source_uuid':str(uuid4())})
  assert bad.status_code==409
  mapped=all('/work/vst/'+n in Path('/proc/'+str(config['obs_pid'])+'/maps').read_text(errors='replace') for n in ('compressor-stereo.so','liblsp-plugins-vst2.so'))
  assert mapped and listing_calls==['GetInputList'] and not any(n.startswith(('Set','Create','Remove')) for n in calls)
  print(json.dumps({'ok':True,'real_obs':True,'real_vst2_loaded':mapped,'audio_and_visual_sources_found':True,
   'selected_identity_verified':True,'incorrect_identity_rejected':True,'list_requests':listing_calls,'inspect_read_only':True}))
asyncio.run(main())
'''
sys.argv=[sys.argv[0],'--obs-vst-managed']
raise SystemExit(isolation.main())
