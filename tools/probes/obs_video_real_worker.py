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
       NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN='p'*43,NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN='w'*43,
       NEWSRS_AGENT_OBS_OUTPUT_PORT=str(port),NEWSRS_AGENT_OBS_OUTPUT_PASSWORD=secret,NEWSRS_AGENT_OBS_OUTPUT_READ_TOKEN='o'*43,
       NEWSRS_AGENT_OBS_VST_PORT=str(port),NEWSRS_AGENT_OBS_VST_PASSWORD=secret,NEWSRS_AGENT_OBS_VST_READ_TOKEN='v'*43,NEWSRS_AGENT_OBS_VST_DIALOG_TOKEN='d'*43)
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
     profile=await ui.post('/api/v1/stream-profiles',json={'name':'Izolovaná zkouška','platform':'custom','width':1280,'height':720,'fps_numerator':30,'fps_denominator':1})
     profile.raise_for_status();profile=profile.json()
     policy=await ui.put('/api/v1/agent-obs-video-reviews/settings',json={'mode':'review','expected_revision':0});policy.raise_for_status()
     mcp_env={**os.environ,'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_VIDEO_PREVIEW,OBS_VIDEO_WRITE,OBS_OUTPUT_READ,OBS_VST_READ,OBS_VST_DIALOG'}
     mcp_env.pop('NEWSRS_AGENT_OBS_OUTPUT_PASSWORD',None);mcp_env.pop('NEWSRS_AGENT_OBS_VIDEO_PASSWORD',None);mcp_env.pop('NEWSRS_AGENT_OBS_VST_PASSWORD',None)
     code="import sys;sys.path[:0]=['/work/backend','/work/packages'];from newsrs.mcp_audio_server import mcp;mcp.run(transport='stdio')"
     params=StdioServerParameters(command=sys.executable,args=['-I','-S','-c',code],env=mcp_env)
     async with Client(params) as mcp:
      actual_mode=(await call('GetProfileParameter',{'parameterCategory':'Output','parameterName':'Mode'}))['parameterValue']
      output=await mcp.call_tool('get_obs_output_profile',{})
      if output.is_error:raise RuntimeError('OBS output profile read failed: '+str(output))
      output_value=output.structured_content['result'];assert output_value['supported']
      assert output_value['mode']=={'Simple':'simple','Advanced':'advanced'}.get(actual_mode,'unknown')
      assert output_value['video_kbps']==400 and output_value['audio_kbps']==96
      assert (await call('GetVideoSettings'))==before
      scene=(await call('GetSceneList'))['currentProgramSceneName']
      kinds=(await call('GetInputKindList'))['inputKinds']
      kind='color_source_v3' if 'color_source_v3' in kinds else 'color_source'
      assert kind in kinds
      synthetic=await call('CreateInput',{'sceneName':scene,'inputName':'NewsRS test VST','inputKind':kind,'inputSettings':{},'sceneItemEnabled':False})
      inventory=await mcp.call_tool('list_obs_vst_sources',{})
      if inventory.is_error:raise RuntimeError('OBS source inventory failed: '+str(inventory))
      assert any(item['source_uuid']==synthetic['inputUuid'] for item in inventory.structured_content['sources'])
      filters=await mcp.call_tool('inspect_obs_vst_source',{'source_name':'NewsRS test VST','source_uuid':synthetic['inputUuid']})
      if filters.is_error:raise RuntimeError('OBS filter inspection failed: '+str(filters))
      assert filters.structured_content['filters']==[] and not filters.structured_content['stream_active']
      dialog={'action':'open_dialog','request_id':str(uuid4()),'source_name':'NewsRS test VST','source_uuid':synthetic['inputUuid'],
              'expected_stream_active':False,'expected_recording_active':False}
      proposed_dialog=await mcp.call_tool('request_obs_vst_dialog',{'request':dialog})
      if proposed_dialog.is_error:raise RuntimeError('OBS dialog request failed: '+str(proposed_dialog))
      assert proposed_dialog.structured_content['status']=='pending'
      assert (await mcp.call_tool('execute_obs_vst_dialog',{'request_id':dialog['request_id']})).is_error
      approval=await ui.post('/api/v1/agent-obs-vst/requests/'+dialog['request_id']+'/accept');approval.raise_for_status()
      opened=await mcp.call_tool('execute_obs_vst_dialog',{'request_id':dialog['request_id']})
      if opened.is_error:raise RuntimeError('OBS dialog execute failed: '+str(opened))
      assert opened.structured_content['status']=='completed' and opened.structured_content['result']=='requested'
      assert (await mcp.call_tool('execute_obs_vst_dialog',{'request_id':dialog['request_id']})).structured_content==opened.structured_content
      await call('StartStream')
      for _ in range(80):
       if (await call('GetStreamStatus'))['outputActive']:break
       await asyncio.sleep(.1)
      else:raise RuntimeError('Synthetic stream did not start')
      active=await mcp.call_tool('preview_stream_profile_apply',{'profile_id':profile['id'],'expected_revision':profile['revision']})
      if active.is_error:raise RuntimeError('Active preview failed: '+str(active))
      assert active.structured_content['ticket'] is None and active.structured_content['valid_for_seconds']==0
      assert (await call('GetVideoSettings'))==before
      await call('StopStream')
      for _ in range(80):
       if not (await call('GetStreamStatus'))['outputActive']:break
       await asyncio.sleep(.1)
      else:raise RuntimeError('Synthetic stream did not stop')
      await asyncio.to_thread(receiver.communicate,timeout=10)
      preview=await mcp.call_tool('preview_stream_profile_apply',{'profile_id':profile['id'],'expected_revision':profile['revision']})
      if preview.is_error:raise RuntimeError('Preview failed: '+str(preview))
      ticket=preview.structured_content['ticket'];assert ticket
      request={'request_id':str(uuid4()),'ticket':ticket}
      proposed=await mcp.call_tool('request_obs_video_apply',{'request':request})
      if proposed.is_error:raise RuntimeError('Request failed: '+str(proposed))
      assert proposed.structured_content['status']=='pending'
      assert (await call('GetVideoSettings'))==before
      blocked=await mcp.call_tool('execute_obs_video_request',{'request':request});assert blocked.is_error
      browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,request['request_id'],'corrupt',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
      out,err=await asyncio.wait_for(browser.communicate(),50)
      if browser.returncode:raise RuntimeError('Browser failed: '+err.decode(errors='replace')[-2000:])
      assert json.loads(out)['ok']
      assert (await call('GetVideoSettings'))==before
      # Start an actual second stream only after the preview and approval.
      receiver=subprocess.Popen(['/work/ffmpeg','-nostdin','-v','error','-listen','1','-i',f'rtmp://127.0.0.1:{recv_port}/live/synthetic','-map','0:v:0','-c','copy','-f','matroska',str(home/'capture-second.mkv')],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
      for _ in range(80):
       if receiver.poll() is not None:raise RuntimeError('Second receiver stopped')
       if any(line.split()[1].endswith(':'+format(recv_port,'04X')) and line.split()[3]=='0A' for line in Path('/proc/net/tcp').read_text().splitlines()[1:]):break
       await asyncio.sleep(.05)
      else:raise RuntimeError('Second receiver unavailable')
      await call('StartStream')
      for _ in range(80):
       if (await call('GetStreamStatus'))['outputActive']:break
       await asyncio.sleep(.1)
      else:raise RuntimeError('Second synthetic stream did not start')
      rejected=await mcp.call_tool('execute_obs_video_request',{'request':request})
      if rejected.is_error:raise RuntimeError('Active execution failed unexpectedly: '+str(rejected))
      rejected_receipt=rejected.structured_content
      assert rejected_receipt['status']=='completed' and rejected_receipt['result']['outcome']=='output_active',rejected_receipt
      assert (await call('GetVideoSettings'))==before
      await call('StopStream')
      for _ in range(80):
       if not (await call('GetStreamStatus'))['outputActive']:break
       await asyncio.sleep(.1)
      else:raise RuntimeError('Second synthetic stream did not stop')
      await asyncio.to_thread(receiver.communicate,timeout=10)
      rejected_replay=await mcp.call_tool('execute_obs_video_request',{'request':request})
      assert not rejected_replay.is_error and rejected_replay.structured_content==rejected_receipt
      assert (await call('GetVideoSettings'))==before
      # The same fence must hold when recording starts after approval.
      preview=await mcp.call_tool('preview_stream_profile_apply',{'profile_id':profile['id'],'expected_revision':profile['revision']})
      if preview.is_error:raise RuntimeError('Recording preview failed: '+str(preview))
      request={'request_id':str(uuid4()),'ticket':preview.structured_content['ticket']};assert request['ticket']
      proposed=await mcp.call_tool('request_obs_video_apply',{'request':request})
      if proposed.is_error:raise RuntimeError('Recording request failed: '+str(proposed))
      assert proposed.structured_content['status']=='pending'
      browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,request['request_id'],'inflight',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
      out,err=await asyncio.wait_for(browser.communicate(),50)
      if browser.returncode:raise RuntimeError('Recording approval failed: '+err.decode(errors='replace')[-2000:])
      assert json.loads(out)['ok'] and (await call('GetVideoSettings'))==before
      await call('StartRecord')
      for _ in range(80):
       if (await call('GetRecordStatus'))['outputActive']:break
       await asyncio.sleep(.1)
      else:raise RuntimeError('Synthetic recording did not start')
      await asyncio.sleep(1)
      assert not (await call('GetStreamStatus'))['outputActive']
      recording_preview=await mcp.call_tool('preview_stream_profile_apply',{'profile_id':profile['id'],'expected_revision':profile['revision']})
      if recording_preview.is_error:raise RuntimeError('Active recording preview failed: '+str(recording_preview))
      assert recording_preview.structured_content['obs']['recording_active'] and recording_preview.structured_content['ticket'] is None
      recording_result=await mcp.call_tool('execute_obs_video_request',{'request':request})
      if recording_result.is_error:raise RuntimeError('Recording execution failed unexpectedly: '+str(recording_result))
      recording_receipt=recording_result.structured_content
      assert recording_receipt['status']=='completed' and recording_receipt['result']['outcome']=='output_active',recording_receipt
      assert (await call('GetVideoSettings'))==before
      stopped_recording=await call('StopRecord')
      for _ in range(80):
       if not (await call('GetRecordStatus'))['outputActive']:break
       await asyncio.sleep(.1)
      else:raise RuntimeError('Synthetic recording did not stop')
      recording_path=Path(stopped_recording['outputPath']).resolve(strict=True)
      assert recording_path.is_relative_to(home.resolve()) and recording_path.is_file() and recording_path.stat().st_size>0
      replay_recording=await mcp.call_tool('execute_obs_video_request',{'request':request})
      assert not replay_recording.is_error and replay_recording.structured_content==recording_receipt
      assert (await call('GetVideoSettings'))==before
      preview=await mcp.call_tool('preview_stream_profile_apply',{'profile_id':profile['id'],'expected_revision':profile['revision']})
      if preview.is_error:raise RuntimeError('Rejection preview failed: '+str(preview))
      request={'request_id':str(uuid4()),'ticket':preview.structured_content['ticket']};assert request['ticket']
      proposed=await mcp.call_tool('request_obs_video_apply',{'request':request})
      if proposed.is_error:raise RuntimeError('Rejection request failed: '+str(proposed))
      browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,request['request_id'],'reject',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
      out,err=await asyncio.wait_for(browser.communicate(),50)
      if browser.returncode:raise RuntimeError('Rejection browser failed: '+err.decode(errors='replace')[-2000:])
      assert json.loads(out)['ok'] and (await call('GetVideoSettings'))==before
      rejected_by_user=await mcp.call_tool('execute_obs_video_request',{'request':request})
      assert rejected_by_user.is_error and (await call('GetVideoSettings'))==before
      # A fresh preview and explicit approval are needed for a later change.
      preview=await mcp.call_tool('preview_stream_profile_apply',{'profile_id':profile['id'],'expected_revision':profile['revision']})
      if preview.is_error:raise RuntimeError('Second preview failed: '+str(preview))
      request={'request_id':str(uuid4()),'ticket':preview.structured_content['ticket']};assert request['ticket']
      proposed=await mcp.call_tool('request_obs_video_apply',{'request':request})
      if proposed.is_error:raise RuntimeError('Second request failed: '+str(proposed))
      assert proposed.structured_content['status']=='pending'
      browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,request['request_id'],'focus-away',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
      out,err=await asyncio.wait_for(browser.communicate(),50)
      if browser.returncode:raise RuntimeError('Second browser failed: '+err.decode(errors='replace')[-2000:])
      assert json.loads(out)['ok'] and (await call('GetVideoSettings'))==before
      result=await mcp.call_tool('execute_obs_video_request',{'request':request})
      if result.is_error:raise RuntimeError('Apply failed: '+str(result))
      receipt=result.structured_content;assert receipt['status']=='completed' and receipt['result']['outcome']=='applied',receipt
      after=await call('GetVideoSettings')
      assert (after['baseWidth'],after['baseHeight'],after['outputWidth'],after['outputHeight'],after['fpsNumerator'],after['fpsDenominator'])==(640,360,1280,720,30,1),after
      replay=await mcp.call_tool('execute_obs_video_request',{'request':request});assert not replay.is_error and replay.structured_content==receipt
      assert not (await call('GetStreamStatus'))['outputActive'] and not (await call('GetRecordStatus'))['outputActive']
      print(json.dumps({'ok':True,'real_obs':True,'obs_version':(await call('GetVersion'))['obsVersion'],'real_mcp':True,'output_profile_matches_obs':True,'output_profile_mode':output_value['mode'],'vst_source_and_empty_filters_read':True,'vst_dialog_request_accepted_by_obs':True,'dialog_receipt_replay':True,'mcp_without_obs_password':True,'browser_approval':True,'browser_rejection_blocked_execution':True,'active_stream_preview_blocked':True,'active_after_approval_blocked':True,'recording_preview_blocked':True,'recording_after_approval_blocked':True,'recording_receipt_replay':True,'recording_file_nonempty':True,'blocked_receipt_replay':True,'fresh_approval_required':True,'synthetic_loopback_rtmp':True,'blocked_before_approval':True,'unchanged_until_execute':True,'readback_matches':True,'replay_receipt':True,'private_network':True,'no_user_profile':True,'stream_stopped':True,'recording_stopped':True}),flush=True)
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
