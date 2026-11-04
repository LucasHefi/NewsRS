"""Exercise the real inspector against a disposable, network-isolated OBS.

Only synthetic values in the throwaway OBS profile are changed by this probe.
The NewsRS inspector itself is instrumented to prove it issues no writes.
"""
import sys
import obs_runtime_isolation as isolation

isolation.NEWSRS_EXPERIMENT = r'''
import asyncio,json,sys
sys.path[:0]=['/work/backend','/work/packages']
from uuid import uuid4
from websockets.asyncio.client import connect
from newsrs.obs_status import _send,_receive,_token
from newsrs import obs_output_inspect as inspector
config=json.loads(sys.stdin.readline())

async def set_fixture(values):
 async with connect('ws://127.0.0.1:'+str(config['port']),proxy=None) as ws:
  hello=await _receive(ws); auth=hello['d']['authentication']
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(config['password'],auth['salt'],auth['challenge'])}})
  assert (await _receive(ws))['op']==2
  for category,name,value in values:
   request_id=str(uuid4())
   await _send(ws,{'op':6,'d':{'requestType':'SetProfileParameter','requestId':request_id,'requestData':{'parameterCategory':category,'parameterName':name,'parameterValue':value}}})
   reply=await _receive(ws)
   assert reply['d']['requestId']==request_id and reply['d']['requestStatus']['result'] is True

async def main():
 calls=[]; original=inspector._call
 async def audited(ws,name,parameter=None):
  calls.append(name)
  return await original(ws,name,parameter)
 inspector._call=audited
 await set_fixture([('Output','Mode','Simple'),('SimpleOutput','VBitrate','6100'),('SimpleOutput','ABitrate','160'),('SimpleOutput','StreamEncoder','x264'),('SimpleOutput','StreamAudioEncoder','aac'),('Audio','SampleRate','48000'),('Audio','ChannelSetup','Stereo')])
 simple=await inspector.inspect(config['port'],config['password'])
 assert simple['mode']=='simple' and simple['video_kbps']==6100 and simple['audio_kbps']==160, simple
 assert simple['video_codec']=='h264' and simple['audio_sample_rate']==48000 and simple['audio_channels']==2, simple
 await set_fixture([('Output','Mode','Advanced'),('AdvOut','Encoder','obs_x264'),('AdvOut','AudioEncoder','ffmpeg_aac'),('AdvOut','TrackIndex','2'),('AdvOut','Track2Bitrate','192')])
 advanced=await inspector.inspect(config['port'],config['password'])
 assert advanced['mode']=='advanced' and advanced['video_kbps'] is None and advanced['audio_track']==2 and advanced['audio_kbps']==192, advanced
 assert set(calls)=={'GetVersion','GetProfileList','GetProfileParameter'}, calls
 print(json.dumps({'ok':True,'simple':simple,'advanced':advanced,'inspector_requests':sorted(set(calls))}))
asyncio.run(main())
'''
sys.argv = [sys.argv[0], '--obs-integration-software']
raise SystemExit(isolation.main())
