"""Measure OBS profile bitrate changes in two synthetic local RTMP streams.

Runs the installed OBS executable only inside obs_runtime_isolation's throwaway
home, network namespace, private display and software renderer. No user profile,
physical audio device, destination or account is used.
"""
import sys
import obs_runtime_isolation as isolation

isolation.NEWSRS_EXPERIMENT = r'''
import asyncio,json,os,re,socket,subprocess,sys,time
from pathlib import Path
from uuid import uuid4
sys.path[:0]=['/work/backend','/work/packages']
from websockets.asyncio.client import connect
from newsrs.obs_status import _send,_receive,_token
from newsrs.obs_output_inspect import inspect
config=json.loads(sys.stdin.readline())
import random,wave
video_source='/work/home/synthetic-video.y4m'; audio_source='/work/home/synthetic-noise.wav'
rng=random.Random(42)
with open(video_source,'wb') as target:
 target.write(b'YUV4MPEG2 W640 H360 F15:1 Ip A0:0 C420jpeg\n')
 for _ in range(45):target.write(b'FRAME\n'+rng.randbytes(640*360*3//2))
with wave.open(audio_source,'wb') as audio:
 audio.setnchannels(2); audio.setsampwidth(2); audio.setframerate(48000); audio.writeframes(rng.randbytes(48000*4*3))

async def main():
 async with connect('ws://127.0.0.1:'+str(config['port']),proxy=None) as ws:
  hello=await _receive(ws); auth=hello['d']['authentication']
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(config['password'],auth['salt'],auth['challenge']),'eventSubscriptions':0}})
  assert (await _receive(ws))['op']==2
  async def call(kind,data=None):
   request_id=str(uuid4()); req={'requestType':kind,'requestId':request_id}
   if data is not None:req['requestData']=data
   await _send(ws,{'op':6,'d':req}); reply=await _receive(ws); result=reply['d']
   if reply['op']!=7 or result['requestId']!=request_id or not result['requestStatus']['result']:raise RuntimeError('OBS request failed: '+kind)
   return result.get('responseData',{})
  async def param(section,name,value):
   await call('SetProfileParameter',{'parameterCategory':section,'parameterName':name,'parameterValue':str(value)})
  assert (await call('GetStreamStatus'))['outputActive'] is False
  assert (await call('GetRecordStatus'))['outputActive'] is False
  await call('SetVideoSettings',{'baseWidth':640,'baseHeight':360,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
  for cat,key,value in [('Output','Mode','Simple'),('SimpleOutput','StreamEncoder','x264'),('SimpleOutput','StreamAudioEncoder','aac')]: await param(cat,key,value)
  scene=(await call('GetCurrentProgramScene'))['currentProgramSceneName']
  await call('CreateInput',{'sceneName':scene,'inputName':'NewsRS synthetic video','inputKind':'ffmpeg_source',
    'inputSettings':{'is_local_file':True,'local_file':video_source,'looping':True,'restart_on_activate':True},'sceneItemEnabled':True})
  await call('CreateInput',{'sceneName':scene,'inputName':'NewsRS synthetic audio','inputKind':'ffmpeg_source',
    'inputSettings':{'is_local_file':True,'local_file':audio_source,'looping':True,'restart_on_activate':True},'sceneItemEnabled':True})
  results=[]
  for index,(video,audio) in enumerate([(400,96),(1400,192)]):
   await param('SimpleOutput','VBitrate',video); await param('SimpleOutput','ABitrate',audio)
   with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
   capture='/work/home/output-'+str(index)+'.mkv'
   receiver=subprocess.Popen(['/usr/bin/ffmpeg','-nostdin','-v','error','-listen','1','-i',f'rtmp://127.0.0.1:{port}/live/newsrs-synthetic',
      '-map','0:v:0','-map','0:a:0','-c','copy','-f','matroska',capture],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
   try:
    for _ in range(80):
     if receiver.poll() is not None:raise RuntimeError('receiver exited')
     if any(line.split()[1].endswith(':'+format(port,'04X')) and line.split()[3]=='0A' for line in Path('/proc/net/tcp').read_text().splitlines()[1:]):break
     await asyncio.sleep(.05)
    else:raise RuntimeError('receiver not listening')
    await call('SetStreamServiceSettings',{'streamServiceType':'rtmp_custom','streamServiceSettings':{'server':f'rtmp://127.0.0.1:{port}/live','key':'newsrs-synthetic'}})
    await call('StartStream'); await asyncio.sleep(3)
    if index==0:
     if not (await call('GetStreamStatus'))['outputActive']:raise RuntimeError('stream did not become active')
     await param('SimpleOutput','VBitrate',1400); await param('SimpleOutput','ABitrate',192)
     assert (await call('GetProfileParameter',{'parameterCategory':'SimpleOutput','parameterName':'VBitrate'}))['parameterValue']=='1400'
     displayed=await inspect(config['port'],config['password'])
     assert displayed['video_kbps']==1400 and displayed['audio_kbps']==192
    await asyncio.sleep(5)
    if not (await call('GetStreamStatus'))['outputActive']:
     err=receiver.stderr.read().decode('utf-8','replace')[-900:] if receiver.poll() is not None else 'receiver still running'
     raise RuntimeError('stream stopped early: '+err+'; OBS: '+' | '.join(x[:140] for x in Path('/work/home/obs-test.log').read_text(errors='replace').splitlines() if any(k in x.lower() for k in ('error','failed','x264','streaming','warning')))[-300:])
    await call('StopStream')
    for _ in range(40):
     if not (await call('GetStreamStatus'))['outputActive']:break
     await asyncio.sleep(.1)
    else:raise RuntimeError('stream did not stop')
    try:_,errors=receiver.communicate(timeout=7)
    except subprocess.TimeoutExpired:raise RuntimeError('receiver did not terminate')
    if receiver.returncode not in (0,1):raise RuntimeError('receiver failed')
   finally:
    if receiver.poll() is None:receiver.kill();receiver.wait(timeout=3)
   metadata=subprocess.run(['/usr/bin/ffmpeg','-hide_banner','-i',capture],capture_output=True,text=True,timeout=5).stderr
   match=re.search(r'Duration: (\d+):(\d+):(\d+\.\d+)',metadata)
   if match is None:raise RuntimeError('capture duration unavailable')
   duration=int(match[1])*3600+int(match[2])*60+float(match[3])
   if not 4 <= duration <= 20:raise RuntimeError('unexpected capture duration')
   rates={}
   for kind,selector in [('video','0:v:0'),('audio','0:a:0')]:
    raw='/work/home/packets-'+str(index)+'-'+kind+'.bin'
    extracted=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-y','-i',capture,'-map',selector,'-c','copy','-f','data',raw],capture_output=True,timeout=5)
    if extracted.returncode:raise RuntimeError('cannot extract '+kind+': '+extracted.stderr.decode('utf-8','replace')[-500:])
    size=Path(raw).stat().st_size
    if size < 1000:raise RuntimeError('too little '+kind+' data')
    rates[kind]={'approx_kbps':round(size*8/duration/1000,1),'bytes':size}
   results.append({'configured_video_kbps':video,'configured_audio_kbps':audio,'capture_duration_seconds':duration,'measured_packets':rates})
  assert 300 < results[0]['measured_packets']['video']['approx_kbps'] < 550,results
  assert 65 < results[0]['measured_packets']['audio']['approx_kbps'] < 130,results
  assert results[1]['measured_packets']['video']['approx_kbps'] > results[0]['measured_packets']['video']['approx_kbps']*1.5,results
  assert results[1]['measured_packets']['audio']['approx_kbps'] > results[0]['measured_packets']['audio']['approx_kbps']*1.4,results
  print(json.dumps({'ok':True,'settings_changed_while_idle':True,'profile_write_accepted_during_stream':True,'newsrs_reads_changed_profile_while_old_stream_continues':True,'two_sequential_local_rtmp_streams':True,'results':results}))
asyncio.run(main())
'''
sys.argv=[sys.argv[0],'--obs-stream-control']
raise SystemExit(isolation.main())
