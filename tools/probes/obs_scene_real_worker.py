"""Private-network OBS, real MCP client and browser approval fixture."""
import asyncio,json,os,secrets,socket,subprocess,sys,threading,time
from pathlib import Path
from uuid import uuid4
if len(sys.argv)!=3 or sys.argv[1]!='--isolated-worker':raise SystemExit('Use isolated launcher')
home=Path('/work/home')
if Path('/home/jolanda').exists() or Path('/dev/snd').exists() or Path('/run/user/1000').exists() or os.environ.get('HOME')!=str(home):raise SystemExit('Unsafe isolation')
with socket.socket() as s:
 s.settimeout(.5)
 if s.connect_ex(('127.0.0.1',int(sys.argv[2])))==0:raise SystemExit('Host network accessible')
sys.path[:0]=['/work/backend','/work/packages']
from newsrs.obs_status import _send,_receive,_token,_log
from websockets.asyncio.client import connect
from newsrs.migrate import upgrade_database
import uvicorn

obs=x=receiver=None
try:
 Path('/tmp/.X11-unix').mkdir(mode=0o1777,exist_ok=True)
 x=subprocess.Popen(['/usr/bin/Xvfb',':97','-screen','0','1280x720x24','-nolisten','tcp','-noreset'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 for _ in range(100):
  if Path('/tmp/.X11-unix/X97').exists():break
  if x.poll() is not None:raise RuntimeError('X server stopped')
  time.sleep(.05)
 else:raise RuntimeError('X server unavailable')
 with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
 secret=secrets.token_urlsafe(32);cfg=home/'.config/obs-studio/plugin_config/obs-websocket/config.json';cfg.parent.mkdir(parents=True)
 cfg.write_text(json.dumps({'first_load':False,'server_enabled':True,'server_port':port,'auth_required':True,'server_password':secret,'alerts_enabled':False}))
 (home/'.config/obs-studio/user.ini').write_text('[General]\nFirstRun=true\n')
 profile=home/'.config/obs-studio/basic/profiles/Untitled';profile.mkdir(parents=True)
 (profile/'basic.ini').write_text('[General]\nName=Untitled\n[Output]\nMode=Simple\n[SimpleOutput]\nStreamEncoder=x264\nVBitrate=400\nABitrate=96\n')
 env={**os.environ,'DISPLAY':':97','XDG_CONFIG_HOME':str(home/'.config'),'XDG_DATA_HOME':str(home/'.local/share'),'XDG_CACHE_HOME':str(home/'.cache'),'QT_QPA_PLATFORM':'xcb','XDG_SESSION_TYPE':'x11','NO_AT_BRIDGE':'1','ALSA_CONFIG_PATH':'/dev/null','PULSE_SERVER':'unix:/work/no-pulse'}
 log=(home/'obs.log').open('w+')
 obs=subprocess.Popen(['/usr/bin/obs','--multi','--disable-updater','--disable-missing-files-check'],env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
 for _ in range(300):
  if obs.poll() is not None:raise RuntimeError('OBS stopped')
  try:
   with socket.create_connection(('127.0.0.1',port),timeout=.1):break
  except OSError:time.sleep(.1)
 else:raise RuntimeError('OBS websocket unavailable')
 async def run():
  global receiver
  async with connect('ws://127.0.0.1:'+str(port),proxy=None,logger=_log) as ws:
   hello=await _receive(ws);auth=hello['d']['authentication']
   await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(secret,auth['salt'],auth['challenge']),'eventSubscriptions':0}});assert (await _receive(ws))['op']==2
   async def call(kind,data=None):
    identifier=str(uuid4());value={'requestType':kind,'requestId':identifier}
    if data is not None:value['requestData']=data
    await _send(ws,{'op':6,'d':value});reply=await _receive(ws);result=reply['d']
    if reply['op']!=7 or result['requestId']!=identifier or not result['requestStatus']['result']:raise RuntimeError('OBS request failed '+kind+': '+str(result.get('requestStatus',{}).get('code')))
    return result.get('responseData',{})
   for _ in range(40):
    try:initial=await call('GetStreamStatus');break
    except RuntimeError as error:
     if '207' not in str(error):raise
     await asyncio.sleep(.25)
   else:raise RuntimeError('OBS output unavailable')
   assert not initial['outputActive']
   await call('SetVideoSettings',{'baseWidth':640,'baseHeight':360,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
   before=await call('GetVideoSettings')
   for category,key,value in [('Output','Mode','Simple'),('SimpleOutput','StreamEncoder','x264'),('SimpleOutput','VBitrate','400'),('SimpleOutput','FilePath',str(home)),('SimpleOutput','RecQuality','Stream')]:
    await call('SetProfileParameter',{'parameterCategory':category,'parameterName':key,'parameterValue':value})
   with socket.socket() as s:s.bind(('127.0.0.1',0));recv_port=s.getsockname()[1]
   receiver=subprocess.Popen(['/work/ffmpeg','-nostdin','-v','error','-listen','1','-i',f'rtmp://127.0.0.1:{recv_port}/live/synthetic','-map','0:v:0','-c','copy','-f','matroska',str(home/'capture.mkv')],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
   for _ in range(80):
    if receiver.poll() is not None:raise RuntimeError('Receiver stopped')
    if any(line.split()[1].endswith(':'+format(recv_port,'04X')) and line.split()[3]=='0A' for line in Path('/proc/net/tcp').read_text().splitlines()[1:]):break
    await asyncio.sleep(.05)
   else:raise RuntimeError('Receiver unavailable')
   await call('SetStreamServiceSettings',{'streamServiceType':'rtmp_custom','streamServiceSettings':{'server':f'rtmp://127.0.0.1:{recv_port}/live','key':'synthetic'}})
   data=home/'data';data.mkdir();os.environ.update(NEWSRS_DATA_DIR=str(data),NEWSRS_AGENT_OBS_VIDEO_PORT=str(port),NEWSRS_AGENT_OBS_VIDEO_PASSWORD=secret,
       NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN='p'*43,NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN='w'*43, NEWSRS_AGENT_OBS_CONTROL_PORT=str(port),NEWSRS_AGENT_OBS_CONTROL_PASSWORD=secret,NEWSRS_AGENT_OBS_STREAM_PREVIEW_TOKEN='v'*43,NEWSRS_AGENT_OBS_STREAM_START_TOKEN='a'*43,NEWSRS_AGENT_OBS_STREAM_STOP_TOKEN='b'*43,NEWSRS_AGENT_OBS_SCENE_PORT=str(port),NEWSRS_AGENT_OBS_SCENE_PASSWORD=secret,NEWSRS_AGENT_OBS_SCENE_PREVIEW_TOKEN='x'*43,NEWSRS_AGENT_OBS_SCENE_SWITCH_TOKEN='y'*43,NEWSRS_AGENT_OBS_SCENE_AUDIO_TOKEN='z'*43)
   upgrade_database(data/'newsrs.sqlite3')
   from newsrs.main import app
   from newsrs.agent_audio_api import app as agent_app
   from newsrs.local_ui import mount_web
   from mcp import Client
   from mcp.client.stdio import StdioServerParameters
   import httpx
   def free_port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
   http_port=free_port();agent_port=free_port();origin=f'http://127.0.0.1:{http_port}'
   os.environ.update(NEWSRS_AGENT_OBS_SCENE_PAGE_PORT=str(http_port),NEWSRS_AGENT_OBS_SCENE_AUDIO_PORT=str(free_port()),
       NEWSRS_AGENT_OBS_SCENE_CREATE_READ_TOKEN='c'*43,NEWSRS_AGENT_OBS_SCENE_CREATE_WRITE_TOKEN='d'*43)
   app.state.desktop_origin=origin;mount_web(app,Path('/work/frontend'))
   servers=[uvicorn.Server(uvicorn.Config(a,host='127.0.0.1',port=p,log_level='warning',proxy_headers=False,access_log=False)) for a,p in [(app,http_port),(agent_app,agent_port)]]
   threads=[threading.Thread(target=s.run,daemon=True) for s in servers]
   for t in threads:t.start()
   try:
    for _ in range(300):
     if all(s.started for s in servers):break
     await asyncio.sleep(.1)
    else:raise RuntimeError('Application unavailable')
    async with httpx.AsyncClient(base_url=origin,timeout=10,trust_env=False) as ui:
     mcp_env={**os.environ,'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_SCENE_PREVIEW,OBS_SCENE_SWITCH,OBS_SCENE_AUDIO,OBS_SCENE_CREATE_READ,OBS_SCENE_CREATE_WRITE'}
     code="import sys;sys.path[:0]=['/work/backend','/work/packages'];from newsrs.mcp_audio_server import mcp;mcp.run(transport='stdio')"
     params=StdioServerParameters(command=sys.executable,args=['-I','-S','-c',code],env=mcp_env)
     original=(await call('GetSceneList'))['currentProgramSceneName']
     name='NewsRS scéna '+uuid4().hex
     await call('CreateScene',{'sceneName':name})
     other='Izolovaná jiná scéna'
     await call('CreateScene',{'sceneName':other})
     if (await call('GetSceneList'))['currentProgramSceneName']!=original:
      await call('SetCurrentProgramScene',{'sceneName':original})
     async with Client(params) as mcp:
      capabilities=await mcp.call_tool('get_obs_scene_create_capabilities',{})
      assert not capabilities.is_error,capabilities
      visual=(await ui.post('/api/v1/visual/scenes',json={'name':'Izolovaná obrazová scéna'})).json()
      playlist=(await ui.get('/api/v1/playlist')).json()
      creation={'request_id':str(uuid4()),'visual_scene_id':visual['id'],'expected_scene_revision':visual['revision'],
                'show_current':False,'include_playlist_audio':True,'audio_kind':'live','expected_playlist_revision':playlist['revision']}
      preflight=await ui.post(f'http://127.0.0.1:{agent_port}/api/v1/obs-scene-creation/requests',json=creation,headers={'Authorization':'Bearer '+os.environ['NEWSRS_AGENT_OBS_SCENE_CREATE_WRITE_TOKEN']})
      requested=await mcp.call_tool('request_obs_scene_create',{'request':creation})
      suffix=creation['request_id'].replace('-','');created_scene='NewsRS scéna '+suffix
      if preflight.status_code==409 and preflight.json().get('detail')=='Scénu nyní nelze připravit: unsupported':
       assert capabilities.structured_content['browser_source'] is False
       assert requested.is_error
       assert created_scene not in [item['sceneName'] for item in (await call('GetSceneList'))['scenes']]
       creation_result='browser_source_unsupported_no_write'
      else:
       assert capabilities.structured_content['browser_source'] is True
       if preflight.status_code!=200:raise RuntimeError('Scene creation preflight rejected: '+str(preflight.json().get('detail')))
       assert not requested.is_error and requested.structured_content['status']=='pending',requested
       assert (await mcp.call_tool('execute_obs_scene_create',{'request_id':creation['request_id']})).is_error
       approved=await ui.post('/api/v1/agent-obs-scene-create/requests/'+creation['request_id']+'/accept');approved.raise_for_status()
       result=await mcp.call_tool('execute_obs_scene_create',{'request_id':creation['request_id']})
       assert not result.is_error and result.structured_content['result']=='created',result
       scene_items=(await call('GetSceneItemList',{'sceneName':created_scene}))['sceneItems']
       assert {item['sourceName'] for item in scene_items}=={'NewsRS obraz '+suffix,'NewsRS zvuk '+suffix}
       assert next(item for item in scene_items if item['sourceName']=='NewsRS zvuk '+suffix)['sceneItemEnabled'] is False
       replay=await mcp.call_tool('execute_obs_scene_create',{'request_id':creation['request_id']});assert not replay.is_error and replay.structured_content==result.structured_content
       creation_result='created_with_disabled_audio'
      for decision in ('reject','stale','accept'):
       preview=await mcp.call_tool('preview_obs_scene',{'intent':{'scene_name':name,'action':'scene'}})
       if preview.is_error:raise RuntimeError('Preview failed: '+str(preview))
       assert preview.structured_content['outcome']=='preview',preview
       args={'request_id':str(uuid4()),'ticket':preview.structured_content['ticket']}
       proposed=await mcp.call_tool('request_obs_scene_switch',args)
       assert not proposed.is_error and proposed.structured_content['status']=='pending',proposed
       assert (await mcp.call_tool('execute_obs_scene_switch',args)).is_error
       browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,args['request_id'],'accept' if decision=='stale' else decision,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
       out,err=await asyncio.wait_for(browser.communicate(),60)
       if browser.returncode:raise RuntimeError('Browser failed: '+err.decode(errors='replace')[-2000:])
       assert json.loads(out)['ok']
       assert (await call('GetSceneList'))['currentProgramSceneName']==original
       if decision=='stale':await call('SetCurrentProgramScene',{'sceneName':other})
       result=await mcp.call_tool('execute_obs_scene_switch',args)
       if decision=='reject':
        assert result.is_error and (await call('GetSceneList'))['currentProgramSceneName']==original
       elif decision=='stale':
        assert not result.is_error and result.structured_content['status']=='completed' and result.structured_content['result']=='conflict',result
        assert (await call('GetSceneList'))['currentProgramSceneName']==other
        replay=await mcp.call_tool('execute_obs_scene_switch',args);assert not replay.is_error and replay.structured_content==result.structured_content
        await call('SetCurrentProgramScene',{'sceneName':original})
       else:
        assert not result.is_error and result.structured_content['status']=='completed' and result.structured_content['result']=='changed',result
        assert (await call('GetSceneList'))['currentProgramSceneName']==name
        replay=await mcp.call_tool('execute_obs_scene_switch',args);assert not replay.is_error and replay.structured_content==result.structured_content
      audio_name='NewsRS zvuk '+name.removeprefix('NewsRS scéna ')
      audio_port=free_port()
      created=await call('CreateInput',{'sceneName':name,'inputName':audio_name,'inputKind':'ffmpeg_source','sceneItemEnabled':False,'inputSettings':{'is_local_file':False,'input':f'http://127.0.0.1:{audio_port}/live/audio.ts','input_format':'mpegts','ffmpeg_options':'probesize=32768 analyzeduration=0','restart_on_activate':True,'close_when_inactive':True}})
      item_id=created['sceneItemId']
      async def enabled():return (await call('GetSceneItemEnabled',{'sceneName':name,'sceneItemId':item_id}))['sceneItemEnabled']
      assert not await enabled()
      intent={'scene_name':name,'action':'audio_on','audio_name':audio_name,'audio_port':audio_port,'audio_kind':'live'}
      preview=await mcp.call_tool('preview_obs_scene',{'intent':intent})
      assert not preview.is_error and preview.structured_content['outcome']=='preview',preview
      stale={'action':'audio_on','request_id':str(uuid4()),'ticket':preview.structured_content['ticket']}
      proposed=await mcp.call_tool('request_obs_scene_audio',stale)
      assert not proposed.is_error and proposed.structured_content['status']=='pending'
      browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,stale['request_id'],'accept',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
      out,err=await asyncio.wait_for(browser.communicate(),60)
      if browser.returncode:raise RuntimeError('Stale audio browser failed: '+err.decode(errors='replace')[-2000:])
      rules=(await ui.get('/api/v1/playlist/rules')).json()
      changed=await ui.put('/api/v1/playlist/rules',json={'repeat':rules['repeat'],'skip_invalid':not rules['skip_invalid'],'auto_add_approved':rules['auto_add_approved'],'expected_revision':rules['revision']})
      changed.raise_for_status()
      result=await mcp.call_tool('execute_obs_scene_audio',stale)
      assert not result.is_error and result.structured_content['result']=='playlist_changed',result
      assert not await enabled()
      replay=await mcp.call_tool('execute_obs_scene_audio',stale);assert not replay.is_error and replay.structured_content==result.structured_content
      for action in ('audio_on','audio_off'):
       intent={'scene_name':name,'action':action,'audio_name':audio_name,'audio_port':audio_port,'audio_kind':'live'}
       preview=await mcp.call_tool('preview_obs_scene',{'intent':intent})
       if preview.is_error:raise RuntimeError('Audio preview failed: '+str(preview))
       assert preview.structured_content['outcome']=='preview',preview
       args={'action':action,'request_id':str(uuid4()),'ticket':preview.structured_content['ticket']}
       proposed=await mcp.call_tool('request_obs_scene_audio',args)
       assert not proposed.is_error and proposed.structured_content['status']=='pending',proposed
       assert (await mcp.call_tool('execute_obs_scene_audio',args)).is_error
       assert await enabled()==(action=='audio_off')
       browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,args['request_id'],'accept',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
       out,err=await asyncio.wait_for(browser.communicate(),60)
       if browser.returncode:raise RuntimeError('Audio browser failed: '+err.decode(errors='replace')[-2000:])
       assert json.loads(out)['ok'] and await enabled()==(action=='audio_off')
       result=await mcp.call_tool('execute_obs_scene_audio',args)
       if result.is_error:raise RuntimeError('Audio execution failed: '+str(result))
       assert result.structured_content['status']=='completed' and result.structured_content['result']=='changed',result
       assert await enabled()==(action=='audio_on')
       replay=await mcp.call_tool('execute_obs_scene_audio',args);assert not replay.is_error and replay.structured_content==result.structured_content
      print(json.dumps({'ok':True,'real_obs':True,'obs_version':(await call('GetVersion'))['obsVersion'],'real_mcp':True,'scene_creation':creation_result,'browser_approval_and_rejection':True,'corrupt_response_recovered':True,'scene_changed_after_approval_blocked':True,'scene_readback':True,'audio_enabled_and_disabled':True,'audio_readback':True,'changed_playlist_rules_blocked_audio':True,'replayed_receipt':True,'private_network':True,'no_user_profile':True,'no_stream':True,'audio_endpoint_not_running':True}),flush=True)
   finally:
    for s in servers:s.should_exit=True
    for t in threads:await asyncio.to_thread(t.join,10)
 asyncio.run(run())
finally:
 for process in (receiver,obs,x):
  if process is not None and process.poll() is None:
   process.terminate()
   try:process.wait(timeout=8)
   except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
