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

x=None;obs=None;web=None;fixture=None;orca=None
try:
 Path('/tmp/.X11-unix').mkdir(mode=0o1777,exist_ok=True)
 x=subprocess.Popen(['/usr/bin/Xvfb',':97','-screen','0','1280x720x24','-nolisten','tcp','-noreset'],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
 for _ in range(100):
  if Path('/tmp/.X11-unix/X97').exists():break
  if x.poll() is not None:raise RuntimeError('Xvfb exited: '+x.stderr.read()[-500:])
  time.sleep(.05)
 else:raise RuntimeError('No private X display.')
 if os.environ.get('NEWSRS_SYNC_ORCA')=='1':
  Path('/run/user/0').mkdir(mode=0o700,parents=True,exist_ok=True)
  os.environ.update(DISPLAY=':97',XDG_RUNTIME_DIR='/run/user/0',XDG_CONFIG_HOME=str(home/'.config'),XDG_CACHE_HOME=str(home/'.cache'),XDG_DATA_HOME=str(home/'.local/share'),NO_AT_BRIDGE='0',GTK_MODULES='gail:atk-bridge',PULSE_SERVER='unix:/work/no-pulse',SPEECHD_CMD='/work/no-speech-dispatcher')
  orca=subprocess.Popen(['/usr/bin/orca','--debug-file',str(home/'orca.log')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  time.sleep(3)
  if orca.poll() is not None:raise RuntimeError('Orca stopped')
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
 from newsrs.local_ui import mount_web
 origin=f'http://127.0.0.1:{http_port}';app.state.desktop_origin=origin;mount_web(app,Path('/work/frontend'))
 web=uvicorn.Server(uvicorn.Config(observed,host='127.0.0.1',port=http_port,log_level='critical',access_log=False,proxy_headers=False))
 thread=threading.Thread(target=web.run,daemon=True);thread.start()
 for _ in range(200):
  if web.started:break
  time.sleep(.05)
 else:raise RuntimeError('Test API did not start')
 entries=[row['id'] for row in client.get('/api/v1/playlist').json()['entries']]

 agent_process=None
 try:
  with socket.socket() as reserved:reserved.bind(('127.0.0.1',0));agent_port=reserved.getsockname()[1]
  read='J'*43;write='N'*43
  agent_env={**os.environ,'NEWSRS_AGENT_OBS_SYNC_PORT':str(port),'NEWSRS_AGENT_OBS_SYNC_PASSWORD':secret,'NEWSRS_AGENT_OBS_SYNC_PREVIEW_TOKEN':read,'NEWSRS_AGENT_OBS_SYNC_WRITE_TOKEN':write}
  bootstrap="import sys;sys.path[:0]=['/work/backend','/work/packages'];import uvicorn;from newsrs.agent_audio_api import app;uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False,log_level='critical')"
  agent_process=subprocess.Popen([sys.executable,'-I','-S','-c',bootstrap,str(agent_port)],env=agent_env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  for _ in range(200):
   if agent_process.poll() is not None:raise RuntimeError('Agent process stopped')
   try:
    with socket.create_connection(('127.0.0.1',agent_port),timeout=.1):break
   except OSError:time.sleep(.05)
  else:raise RuntimeError('Agent process unavailable')
  async def run():
   from mcp import Client
   from mcp.client.stdio import StdioServerParameters
   async with connect('ws://127.0.0.1:'+str(port),proxy=None,logger=_log) as ws:
    hello=await _receive(ws);auth=hello['d']['authentication']
    await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(secret,auth['salt'],auth['challenge']),'eventSubscriptions':0}});assert (await _receive(ws))['op']==2
    async def call(kind,data=None):
     identifier=str(uuid4());request={'requestType':kind,'requestId':identifier}
     if data is not None:request['requestData']=data
     await _send(ws,{'op':6,'d':request});reply=await _receive(ws);result=reply['d']
     if reply['op']!=7 or result['requestId']!=identifier or not result['requestStatus']['result']:raise RuntimeError(kind+' failed: '+str(result['requestStatus'].get('code')))
     return result.get('responseData',{})
    for _ in range(50):
     try:kinds=(await call('GetInputKindList'))['inputKinds'];break
     except RuntimeError as error:
      if '207' not in str(error):raise
      await asyncio.sleep(.2)
    else:raise RuntimeError('OBS input kinds unavailable')
    assert 'vlc_source' in kinds
    assert not (await call('GetStreamStatus'))['outputActive']
    assert not (await call('GetRecordStatus'))['outputActive']
    scene='NewsRS synthetic sync test';name='NewsRS zvuk '+uuid4().hex
    await call('CreateScene',{'sceneName':scene})
    url=f'http://127.0.0.1:{http_port}/api/v1/playlist/entries/{entries[0]}/audio'
    source=await call('CreateInput',{'sceneName':scene,'inputName':name,'inputKind':'vlc_source','inputSettings':{'playlist':[{'value':url}],'loop':False,'shuffle':False,'playback_behavior':'stop_restart'},'sceneItemEnabled':False})
    original=await call('GetInputSettings',{'inputName':name})
    assert [row['value'] for row in original['inputSettings']['playlist']]==[url]
    code="import sys,runpy;sys.path[:0]=['/work/backend','/work/packages'];runpy.run_module('newsrs.mcp_audio_server',run_name='__main__')"
    params=StdioServerParameters(command=sys.executable,args=['-I','-S','-c',code],env={'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_OBS_SYNC_PREVIEW_TOKEN':read,'NEWSRS_AGENT_OBS_SYNC_WRITE_TOKEN':write,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_SYNC_PREVIEW,OBS_SYNC_WRITE'})
    async with Client(params) as mcp:
     policy=await mcp.call_tool('get_obs_sync_policy',{});assert not policy.is_error and policy.structured_content['mode']=='review'
     preview=await mcp.call_tool('preview_obs_playlist_sync',{'intent':{'input_name':name,'audio_port':http_port}})
     if preview.is_error or preview.structured_content['outcome']!='ready':raise RuntimeError('Preview was not ready: '+str(preview.content))
     data={'request_id':str(uuid4()),'ticket':preview.structured_content['ticket']}
     pending=await mcp.call_tool('request_obs_playlist_sync',data);assert not pending.is_error and pending.structured_content['status']=='pending'
     assert (await mcp.call_tool('execute_obs_playlist_sync',data)).is_error
     assert (await call('GetInputSettings',{'inputName':name}))['inputSettings']==original['inputSettings']
     browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/review.cjs',origin,data['request_id'],stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
     output,error=await asyncio.wait_for(browser.communicate(),45)
     if browser.returncode:raise RuntimeError('Browser review failed: '+error.decode(errors='replace')[-2500:])
     assert json.loads(output)['ok']
     if orca is not None:
      if orca.poll() is not None:raise RuntimeError('Orca stopped during review')
      orca.terminate();await asyncio.to_thread(orca.wait,timeout=10)
      spoken=[line for line in (home/'orca.log').read_text(errors='replace').splitlines() if 'SPEECH OUTPUT:' in line]
      checks={name:any(value in line for line in spoken) for name,value in [('approve','Povolit synchronizaci'),('lookup','Ověřit výsledek žádosti')]}
      if not all(checks.values()):raise RuntimeError('Missing Orca speech '+str(checks))
     approved=client.get('/api/v1/agent-obs-sync/requests/'+data['request_id']);assert approved.status_code==200 and approved.json()['status']=='approved'
     assert (await call('GetInputSettings',{'inputName':name}))['inputSettings']==original['inputSettings']
     result=await mcp.call_tool('execute_obs_playlist_sync',data)
     if result.is_error or result.structured_content.get('result')!='applied':raise RuntimeError('Sync failed: '+str(result.content))
     repeated=await mcp.call_tool('execute_obs_playlist_sync',data);assert repeated.structured_content==result.structured_content
     found=await mcp.call_tool('get_obs_sync_request',{'request_id':data['request_id']});assert found.structured_content==result.structured_content
     updated=await call('GetInputSettings',{'inputName':name})
     before=client.get('/api/v1/playlist').json()
     reversed_ids=[entry['id'] for entry in reversed(before['entries'])]
     assert client.put('/api/v1/playlist/order',json={'entry_ids':reversed_ids,'expected_revision':before['revision']}).status_code==200
     preview=await mcp.call_tool('preview_obs_playlist_sync',{'intent':{'input_name':name,'audio_port':http_port}})
     if preview.is_error or preview.structured_content['outcome']!='ready':raise RuntimeError('Second preview was not ready: '+str(preview.content))
     stale={'request_id':str(uuid4()),'ticket':preview.structured_content['ticket']}
     proposed=await mcp.call_tool('request_obs_playlist_sync',stale);assert not proposed.is_error and proposed.structured_content['status']=='pending'
     assert client.post('/api/v1/agent-obs-sync/requests/'+stale['request_id']+'/accept').status_code==200
     changed=client.get('/api/v1/playlist').json()
     assert client.put('/api/v1/playlist/order',json={'entry_ids':entries,'expected_revision':changed['revision']}).status_code==200
     rejected=await mcp.call_tool('execute_obs_playlist_sync',stale)
     assert not rejected.is_error and rejected.structured_content['result']=='changed'
     assert (await call('GetInputSettings',{'inputName':name}))['inputSettings']==updated['inputSettings']
     await call('SetCurrentProgramScene',{'sceneName':scene})
     await call('SetSceneItemEnabled',{'sceneName':scene,'sceneItemId':source['sceneItemId'],'sceneItemEnabled':True})
     for _ in range(50):
      status=await call('GetMediaInputStatus',{'inputName':name})
      if status.get('mediaState')=='OBS_MEDIA_STATE_PLAYING':break
      await asyncio.sleep(.1)
     else:raise RuntimeError('Synthetic VLC source did not start')
     active=await mcp.call_tool('preview_obs_playlist_sync',{'intent':{'input_name':name,'audio_port':http_port}})
     assert not active.is_error and active.structured_content['outcome']=='active'
     await call('SetSceneItemEnabled',{'sceneName':scene,'sceneItemId':source['sceneItemId'],'sceneItemEnabled':False})
    updated=await call('GetInputSettings',{'inputName':name})
    expected=[f'http://127.0.0.1:{http_port}/api/v1/playlist/entries/{entry}/audio' for entry in entries]
    assert [row['value'] for row in updated['inputSettings']['playlist']]==expected
    assert not (await call('GetStreamStatus'))['outputActive'] and not (await call('GetRecordStatus'))['outputActive']
    version=(await call('GetVersion'))['obsVersion']
    print(json.dumps({'ok':True,'obs_version':version,'real_mcp':True,'review_required':True,'browser_keyboard_review_and_recovery':True,'orca_speech_verified':orca is not None,'not_changed_before_approval':True,'replayed_result':True,'playlist_urls_verified':True,'stale_playlist_rejected':True,'active_source_refused':True,'entries':len(expected),'private_network':True,'synthetic_audio':True,'stream_not_started':True,'recording_not_started':True}),flush=True)
  asyncio.run(run())
 finally:
  if agent_process is not None and agent_process.poll() is None:agent_process.terminate();agent_process.wait(timeout=10)
except Exception:
 log=home/'obs.log'
 if log.is_file():
  detail=log.read_text(errors='replace').replace(locals().get('secret',''),'[redacted]')
  print('\n'.join(detail.splitlines()[-25:]),file=sys.stderr)
 raise
finally:
 if web is not None:web.should_exit=True;thread.join(timeout=10)
 if fixture is not None:client.close();engine.dispose();patch.undo()
 if orca is not None and orca.poll() is None:orca.terminate();orca.wait(timeout=5)
 if obs is not None and obs.poll() is None:
  obs.terminate()
  try:obs.wait(timeout=5)
  except subprocess.TimeoutExpired:obs.kill();obs.wait()
 if x is not None and x.poll() is None:
  x.terminate()
  try:x.wait(timeout=3)
  except subprocess.TimeoutExpired:x.kill();x.wait()
