"""Inner half of obs_system_vlc_isolated.py; requires its private sandbox."""
import asyncio, hashlib, json, math, os, secrets, socket, struct, subprocess, sys, threading, time, wave
from pathlib import Path
from uuid import uuid4
if len(sys.argv)!=3 or sys.argv[1]!='--isolated-worker':raise SystemExit('Use the isolated launcher.')
home=Path('/work/home');host_port=int(sys.argv[2])
if Path('/home/jolanda').exists() or Path('/dev/snd').exists() or Path('/run/user/1000').exists() or os.environ.get('HOME')!=str(home):raise SystemExit('Unsafe isolation.')
with socket.socket() as s:
 s.settimeout(.5)
 if s.connect_ex(('127.0.0.1',host_port))==0:raise SystemExit('Host network accessible.')
sys.path[:0]=['/work/backend','/work/backend/tests','/work/packages']
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.main import app
from newsrs.obs_status import _send,_receive,_token,_log
from websockets.asyncio.client import connect
import uvicorn

x=None;obs=None;web=None;fixture=None
try:
 Path('/tmp/.X11-unix').mkdir(mode=0o1777,exist_ok=True)
 x=subprocess.Popen(['/usr/bin/Xvfb',':97','-screen','0','1280x720x24','-nolisten','tcp','-noreset'],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
 for _ in range(100):
  if Path('/tmp/.X11-unix/X97').exists():break
  if x.poll() is not None:raise RuntimeError('Xvfb exited: '+x.stderr.read()[-500:])
  time.sleep(.05)
 else:raise RuntimeError('No private X display.')
 with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
 secret=secrets.token_urlsafe(32);cfg=home/'.config/obs-studio/plugin_config/obs-websocket/config.json';cfg.parent.mkdir(parents=True)
 cfg.write_text(json.dumps({'first_load':False,'server_enabled':True,'server_port':port,'auth_required':True,'server_password':secret,'alerts_enabled':False}))
 (home/'.config/obs-studio/user.ini').write_text('[General]\nFirstRun=true\n')
 recordings=home/'recordings';recordings.mkdir(mode=0o700)
 profile=home/'.config/obs-studio/basic/profiles/Untitled';profile.mkdir(parents=True)
 (profile/'basic.ini').write_text('[General]\nName=Untitled\n[Output]\nMode=Simple\n[SimpleOutput]\nFilePath=/work/home/recordings\nRecQuality=Small\nRecEncoder=x264\nRecAudioEncoder=aac\nRecTracks=1\nRecFormat2=mkv\n')
 env={**os.environ,'DISPLAY':':97','XDG_CONFIG_HOME':str(home/'.config'),'XDG_DATA_HOME':str(home/'.local/share'),'XDG_CACHE_HOME':str(home/'.cache'),'QT_QPA_PLATFORM':'xcb','XDG_SESSION_TYPE':'x11','NO_AT_BRIDGE':'1','ALSA_CONFIG_PATH':'/dev/null','PULSE_SERVER':'unix:/work/no-pulse','LIBGL_ALWAYS_SOFTWARE':'1'}
 output=(home/'obs.log').open('w+')
 obs=subprocess.Popen(['/usr/bin/obs','--multi','--disable-updater','--disable-missing-files-check'],env=env,stdout=output,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
 for _ in range(300):
  if obs.poll() is not None:raise RuntimeError('OBS exited during startup')
  try:
   with socket.create_connection(('127.0.0.1',port),timeout=.1):break
  except OSError:time.sleep(.1)
 else:raise RuntimeError('OBS WebSocket unavailable')
 data=home/'data';data.mkdir(mode=0o700);patch=MonkeyPatch();fixture=fixture_queue(data,patch)
 _,engine,queue,spec,client,*_=fixture
 folder=data/'music-artifacts';folder.mkdir(mode=0o700,exist_ok=True)
 for index in range(2):
  job,created=queue.enqueue('obs-external-synthetic-'+str(index),spec);assert created
  lease=queue.claim();audio=folder/(job.id+'.wav')
  samples=[int(10000*math.sin(2*math.pi*(440 if index==0 else 660)*i/48000)) for i in range(48000*5)]
  pcm=struct.pack('<'+'h'*(len(samples)*2),*(value for sample in samples for value in (sample,sample)))
  with wave.open(str(audio),'wb') as out:out.setnchannels(2);out.setsampwidth(2);out.setframerate(48000);out.writeframes(pcm)
  raw=audio.read_bytes();queue.finish_artifact(job.id,lease.token,hashlib.sha256(raw).hexdigest(),{'bytes':len(raw),'frames':48000*5,'sample_rate':48000,'channels':2,'sample_width':2})
  assert client.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
  assert client.post('/api/v1/playlist/entries',json={'artifact_id':job.id,'expected_revision':index}).status_code==201
 calls=[]
 async def observed(scope,receive,send):
  async def record(message):
   if scope['type']=='http' and scope['path'].startswith('/api/v1/playlist/') and message['type']=='http.response.start':
    calls.append((scope['path'],message['status']))
   await send(message)
  await app(scope,receive,record)
 with socket.socket() as s:s.bind(('127.0.0.1',0));http_port=s.getsockname()[1]
 web=uvicorn.Server(uvicorn.Config(observed,host='127.0.0.1',port=http_port,log_level='critical',access_log=False,proxy_headers=False))
 thread=threading.Thread(target=web.run,daemon=True);thread.start()
 for _ in range(200):
  if web.started:break
  time.sleep(.05)
 else:raise RuntimeError('Test API did not start')
 entries=[row['id'] for row in client.get('/api/v1/playlist').json()['entries']]
 async def run():
  for attempt in range(20):
   try:
    async with connect('ws://127.0.0.1:'+str(port),proxy=None,logger=_log) as ws:
     hello=await _receive(ws);auth=hello['d']['authentication']
     await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(secret,auth['salt'],auth['challenge']),'eventSubscriptions':0}});assert (await _receive(ws))['op']==2
     async def call(kind,data=None):
      identifier=str(uuid4());request={'requestType':kind,'requestId':identifier}
      if data is not None:request['requestData']=data
      await _send(ws,{'op':6,'d':request});response=await _receive(ws);value=response['d']
      if response['op']!=7 or value['requestId']!=identifier or not value['requestStatus']['result']:raise RuntimeError(kind+' failed: '+str(value['requestStatus'].get('code')))
      return value.get('responseData',{})
     kinds=(await call('GetInputKindList'))['inputKinds'];assert 'vlc_source' in kinds
     assert not (await call('GetStreamStatus'))['outputActive']
     assert not (await call('GetRecordStatus'))['outputActive']
     scene=(await call('GetCurrentProgramScene'))['currentProgramSceneName']
     url=f'http://127.0.0.1:{http_port}/api/v1/playlist/local.m3u'
     await call('SetVideoSettings',{'baseWidth':640,'baseHeight':360,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
     for category,key,value in [('Output','Mode','Simple'),('SimpleOutput','RecQuality','Small'),('SimpleOutput','RecEncoder','x264'),('SimpleOutput','RecFormat2','mkv')]:
      await call('SetProfileParameter',{'parameterCategory':category,'parameterName':key,'parameterValue':value})
     await call('SetRecordDirectory',{'recordDirectory':str(recordings)})
     assert (await call('GetRecordDirectory'))['recordDirectory']==str(recordings)
     await call('StartRecord')
     for _ in range(100):
      if (await call('GetRecordStatus'))['outputActive']:break
      await asyncio.sleep(.1)
     else:raise RuntimeError('Recording did not start')
     activated=time.monotonic()
     await call('CreateInput',{'sceneName':scene,'inputName':'Synthetic NewsRS M3U','inputKind':'vlc_source','inputSettings':{'playlist':[{'value':url,'selected':False,'hidden':False}],'loop':False,'shuffle':False,'playback_behavior':'stop_restart'},'sceneItemEnabled':True})
     settings=await call('GetInputSettings',{'inputName':'Synthetic NewsRS M3U'})
     assert settings['inputSettings']['playlist'][0]['value']==url
     playing=False
     for _ in range(200):
      state=await call('GetMediaInputStatus',{'inputName':'Synthetic NewsRS M3U'})
      playing |= state.get('mediaState')=='OBS_MEDIA_STATE_PLAYING'
      paths=[path for path,status in calls if status in (200,206)]
      if playing and all('/api/v1/playlist/entries/'+entry+'/audio' in paths for entry in entries):break
      await asyncio.sleep(.1)
     paths=[path for path,status in calls if status in (200,206)]
     assert playing and '/api/v1/playlist/local.m3u' in paths and all('/api/v1/playlist/entries/'+entry+'/audio' in paths for entry in entries),str(calls)
     assert paths.index('/api/v1/playlist/entries/'+entries[0]+'/audio')<paths.index('/api/v1/playlist/entries/'+entries[1]+'/audio')
     assert client.get('/api/v1/playback/lease/current').json()=={'reported':None}
     await asyncio.sleep(max(0,12-(time.monotonic()-activated)))
     captured=await call('StopRecord')
     for _ in range(80):
      if not (await call('GetRecordStatus'))['outputActive']:break
      await asyncio.sleep(.1)
     else:raise RuntimeError('Recording did not stop')
     assert not (await call('GetStreamStatus'))['outputActive']
     recorded=Path(captured['outputPath']).resolve(strict=True)
     if recorded.parent!=recordings.resolve() or not recorded.is_file() or recorded.stat().st_size>100*1024*1024:raise RuntimeError('Unexpected recording path')
     decoded=subprocess.run(['/work/ffmpeg','-nostdin','-v','error','-i',str(recorded),'-map','0:a:0','-ac','2','-ar','48000','-f','s16le','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=30).stdout
     if len(decoded)%4 or len(decoded)<48000*4:raise RuntimeError('Invalid recorded audio')
     values=struct.unpack('<'+'h'*(len(decoded)//2),decoded);windows=[]
     for start in range(0,len(values)//2-24000+1,24000):
      def magnitude(channel,freq):
       samples=values[start*2+channel:(start+24000)*2:2]
       real=sum(value*math.cos(2*math.pi*freq*i/48000) for i,value in enumerate(samples))
       imag=sum(value*math.sin(2*math.pi*freq*i/48000) for i,value in enumerate(samples))
       return math.hypot(real,imag)/len(samples)
      windows.append([magnitude(0,440),magnitude(0,660),magnitude(1,440),magnitude(1,660)])
     first=[i for i,(l440,l660,r440,r660) in enumerate(windows) if min(l440,r440)>300 and l440>4*l660 and r440>4*r660]
     second=[i for i,(l440,l660,r440,r660) in enumerate(windows) if min(l660,r660)>300 and l660>4*l440 and r660>4*r440]
     if not first or not second or min(first)>=min(second):raise RuntimeError('Synthetic tones missing or out of order')
     version=await call('GetVersion')
     print(json.dumps({'ok':True,'real_system_obs':True,'obs_version':version['obsVersion'],'vlc_source':True,'m3u_loaded':True,'obs_reported_playing':True,'synthetic_audio_requested_in_order':True,'recorded_tones_in_order':True,'decoded_seconds':round(len(values)/2/48000,2),'local_player_reported_none':True,'stream_inactive':True,'recording_stopped':True,'private_profile':True,'private_network':True}))
     return
   except RuntimeError as exc:
    if 'GetInputKindList failed: 207' in str(exc):await asyncio.sleep(.5);continue
    raise
  raise RuntimeError('OBS remained unready')
 asyncio.run(run())
except Exception:
 log=home/'obs.log'
 if log.is_file():
  detail=log.read_text(errors='replace').replace(locals().get('secret',''), '[redacted]')
  print('\n'.join(detail.splitlines()[-35:]),file=sys.stderr)
 raise
finally:
 if web is not None:web.should_exit=True;thread.join(timeout=10)
 if fixture is not None:client.close();engine.dispose();patch.undo()
 if obs is not None and obs.poll() is None:
  obs.terminate()
  try:obs.wait(timeout=5)
  except subprocess.TimeoutExpired:obs.kill();obs.wait()
 if x is not None and x.poll() is None:
  x.terminate()
  try:x.wait(timeout=3)
  except subprocess.TimeoutExpired:x.kill();x.wait()
