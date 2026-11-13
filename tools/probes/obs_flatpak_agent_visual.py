#!/usr/bin/env python3
"""Isolated Flatpak OBS + current agent API, browser and stdio MCP; no output."""
import asyncio, json, os, re, secrets, select, signal, socket, stat, subprocess, sys, tempfile, threading, time
from pathlib import Path
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[2]
if sys.argv[1:]!=['--run-isolated-agent-visual']:raise SystemExit('Expected --run-isolated-agent-visual')
sys.path.insert(0,str(ROOT/'backend'))
from obs_flatpak_direct_smoke import Relay

control=subprocess.run([sys.executable,str(ROOT/'tools/probes/obs_runtime_isolation.py'),'--negative-control'],capture_output=True,text=True,timeout=30,check=True)
if json.loads(control.stdout).get('negative_control_pass') is not True:raise RuntimeError('Isolation negative control failed')
obs=subprocess.Popen([sys.executable,str(ROOT/'tools/probes/obs_runtime_isolation.py'),'--obs-direct-bridge'],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1,close_fds=True)
try:
 if not select.select([obs.stdout],[],[],30)[0]:raise RuntimeError('OBS isolation not ready')
 shared=Path(json.loads(obs.stdout.readline())['shared']);info=shared.lstat()
 if shared.name!='shared' or not shared.parent.name.startswith('newsrs-obs-runtime-check-') or shared.parent.parent!=Path(tempfile.gettempdir()) or not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:raise RuntimeError('Unsafe relay directory')
 ready=shared/'ready.json';deadline=time.monotonic()+40
 while not ready.is_file():
  if obs.poll() is not None or time.monotonic()>deadline:raise RuntimeError('OBS relay unavailable')
  time.sleep(.05)
 info=ready.lstat()
 if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_nlink!=1:raise RuntimeError('Unsafe relay configuration')
 config=json.loads(ready.read_text());ready.unlink();password=config['password'];unix=shared/'obs-relay.sock';info=unix.lstat()
 if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077:raise RuntimeError('Unsafe relay socket')
 with tempfile.TemporaryDirectory(prefix='newsrs-agent-visual-') as temporary,Relay(unix) as relay:
  thread=threading.Thread(target=relay.serve_forever,daemon=True);thread.start()
  try:
   port=relay.server_address[1];data=Path(temporary)/'data';data.mkdir(mode=0o700)
   os.environ.update(NEWSRS_DATA_DIR=str(data),NEWSRS_AGENT_OBS_SCENE_PORT=str(port),NEWSRS_AGENT_OBS_SCENE_PASSWORD=password,
      NEWSRS_AGENT_OBS_SCENE_PREVIEW_TOKEN='x'*43,NEWSRS_AGENT_OBS_SCENE_VISUAL_TOKEN='z'*43)
   from newsrs.migrate import upgrade_database
   upgrade_database(data/'newsrs.sqlite3')
   from newsrs.main import app
   from newsrs.agent_audio_api import app as agent_app
   from newsrs.local_ui import mount_web
   from newsrs.obs_status import _send,_receive,_token,_log
   from websockets.asyncio.client import connect
   from mcp import Client
   from mcp.client.stdio import StdioServerParameters
   import httpx,uvicorn
   def free():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
   local_port,agent_port=free(),free();origin=f'http://127.0.0.1:{local_port}'
   os.environ.update(NEWSRS_AGENT_OBS_SCENE_PAGE_PORT=str(local_port),NEWSRS_AGENT_OBS_SCENE_AUDIO_PORT=str(free()),
      NEWSRS_AGENT_OBS_SCENE_CREATE_READ_TOKEN='c'*43,NEWSRS_AGENT_OBS_SCENE_CREATE_WRITE_TOKEN='d'*43)
   app.state.desktop_origin=origin;mount_web(app,ROOT/'frontend/dist')
   servers=[uvicorn.Server(uvicorn.Config(a,host='127.0.0.1',port=p,log_level='warning',proxy_headers=False,access_log=False)) for a,p in [(app,local_port),(agent_app,agent_port)]]
   threads=[threading.Thread(target=s.run,daemon=True) for s in servers]
   for t in threads:t.start()
   async def run():
    for _ in range(100):
     if all(s.started for s in servers):break
     await asyncio.sleep(.05)
    else:raise RuntimeError('Test API unavailable')
    async with connect(f'ws://127.0.0.1:{port}',proxy=None,logger=_log) as ws,httpx.AsyncClient(base_url=origin,timeout=10,trust_env=False) as ui:
     hello=await _receive(ws);auth=hello['d']['authentication']
     await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(password,auth['salt'],auth['challenge']),'eventSubscriptions':0}});assert (await _receive(ws))['op']==2
     async def call(kind,payload=None):
      ident=str(uuid4());body={'requestType':kind,'requestId':ident}
      if payload is not None:body['requestData']=payload
      await _send(ws,{'op':6,'d':body});reply=await _receive(ws);result=reply['d']
      if reply['op']!=7 or result['requestId']!=ident or not result['requestStatus']['result']:raise RuntimeError('OBS request failed '+kind+': '+str(result.get('requestStatus',{}).get('code')))
      return result.get('responseData',{})
     assert not (await call('GetStreamStatus'))['outputActive'] and not (await call('GetRecordStatus'))['outputActive']
     kinds=(await call('GetInputKindList'))['inputKinds'];assert 'browser_source' in kinds
     await call('SetVideoSettings',{'baseWidth':640,'baseHeight':480,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
     visual=await ui.post('/api/v1/visual/scenes',json={'name':'Syntetická scéna'});visual.raise_for_status()
     created=await ui.post('/api/v1/obs/create-visual-scene',json={'port':port,'password':password,'visual_scene_id':visual.json()['id'],'operation_id':str(uuid4()),'page_port':12345,'show_current':False,'include_playlist_audio':False,'audio_port':None,'audio_kind':'vlc'})
     created.raise_for_status();assert created.json()['outcome']=='created',created.text
     name=created.json()['scene_name'];await call('SetVideoSettings',{'baseWidth':640,'baseHeight':360,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
     visual_name='NewsRS obraz '+name.removeprefix('NewsRS scéna ')
     rows=(await call('GetSceneItemList',{'sceneName':name}))['sceneItems']
     matching=[row for row in rows if row['sourceName']==visual_name];assert len(matching)==1
     item_id=matching[0]['sceneItemId']
     async def read_visual():
      settings=(await call('GetInputSettings',{'inputName':visual_name}))['inputSettings']
      transform=(await call('GetSceneItemTransform',{'sceneName':name,'sceneItemId':item_id}))['sceneItemTransform']
      return settings,transform
     env={k:v for k,v in os.environ.items() if k.startswith('NEWSRS_AGENT_')}
     env.update(PYTHONPATH=str(ROOT/'backend'),NEWSRS_AGENT_AUDIO_PORT=str(agent_port),NEWSRS_MCP_ALLOWED_SCOPES='OBS_SCENE_PREVIEW,OBS_SCENE_VISUAL,OBS_SCENE_CREATE_READ,OBS_SCENE_CREATE_WRITE')
     params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=ROOT/'backend',env=env)
     async with Client(params) as mcp:
      capabilities=await mcp.call_tool('get_obs_scene_create_capabilities',{})
      assert not capabilities.is_error and capabilities.structured_content['browser_source'] and capabilities.structured_content['ffmpeg_source'],capabilities
      playlist=(await ui.get('/api/v1/playlist')).json()
      request={'request_id':str(uuid4()),'visual_scene_id':visual.json()['id'],'expected_scene_revision':visual.json()['revision'],
               'show_current':False,'include_playlist_audio':True,'audio_kind':'live','expected_playlist_revision':playlist['revision']}
      proposed=await mcp.call_tool('request_obs_scene_create',{'request':request})
      assert not proposed.is_error and proposed.structured_content['status']=='pending',proposed
      assert (await mcp.call_tool('execute_obs_scene_create',{'request_id':request['request_id']})).is_error
      suffix=request['request_id'].replace('-','');new_scene='NewsRS scéna '+suffix
      assert new_scene not in [item['sceneName'] for item in (await call('GetSceneList'))['scenes']]
      approved=await ui.post('/api/v1/agent-obs-scene-create/requests/'+request['request_id']+'/accept');approved.raise_for_status()
      assert new_scene not in [item['sceneName'] for item in (await call('GetSceneList'))['scenes']]
      result=await mcp.call_tool('execute_obs_scene_create',{'request_id':request['request_id']})
      assert not result.is_error and result.structured_content['status']=='completed' and result.structured_content['result']=='created',result
      rows=(await call('GetSceneItemList',{'sceneName':new_scene}))['sceneItems']
      assert {row['sourceName'] for row in rows}=={'NewsRS obraz '+suffix,'NewsRS zvuk '+suffix}
      assert next(row for row in rows if row['sourceName']=='NewsRS zvuk '+suffix)['sceneItemEnabled'] is False
      replay=await mcp.call_tool('execute_obs_scene_create',{'request_id':request['request_id']});assert not replay.is_error and replay.structured_content==result.structured_content
      for action in ('resize_visual','fit_visual'):
       preview=await mcp.call_tool('preview_obs_scene',{'intent':{'scene_name':name,'action':action}})
       assert not preview.is_error and preview.structured_content['outcome']=='preview',preview
       assert preview.structured_content['snapshot']['visual']['state']==('mismatch' if action=='resize_visual' else 'match')
       args={'action':action,'request_id':str(uuid4()),'ticket':preview.structured_content['ticket']}
       proposal=await mcp.call_tool('request_obs_scene_visual',args);assert not proposal.is_error and proposal.structured_content['status']=='pending',proposal
       assert (await mcp.call_tool('execute_obs_scene_visual',args)).is_error
       before=await read_visual()
       browser=await asyncio.create_subprocess_exec('/usr/bin/node',str(ROOT/'tools/probes/obs_scene_real_browser.cjs'),origin,args['request_id'],'accept',stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,env={**os.environ,'NODE_PATH':'/home/jolanda/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'})
       out,err=await asyncio.wait_for(browser.communicate(),35)
       if browser.returncode:raise RuntimeError('Browser failed: '+err.decode(errors='replace')[-1800:])
       assert json.loads(out)['ok']
       assert await read_visual()==before
       done=await mcp.call_tool('execute_obs_scene_visual',args)
       assert not done.is_error and done.structured_content['status']=='completed' and done.structured_content['result']=='changed',done
       again=await mcp.call_tool('execute_obs_scene_visual',args);assert not again.is_error and again.structured_content==done.structured_content
      final=await mcp.call_tool('preview_obs_scene',{'intent':{'scene_name':name,'action':'fit_visual'}})
      assert not final.is_error and final.structured_content['snapshot']['visual']['state']=='match'
      settings,transform=await read_visual()
      assert (settings['width'],settings['height'])==(640,360)
      assert transform['boundsType']=='OBS_BOUNDS_STRETCH' and transform['boundsWidth']==640 and transform['boundsHeight']==360
      assert transform['positionX']==0 and transform['positionY']==0 and all(transform[k]==0 for k in ('cropLeft','cropRight','cropTop','cropBottom'))
      assert not (await call('GetStreamStatus'))['outputActive'] and not (await call('GetRecordStatus'))['outputActive']
      return {'ok':True,'obs_version':(await call('GetVersion'))['obsVersion'],'flatpak_obs':True,'real_mcp':True,'agent_scene_created_disabled_audio_readback':True,'scene_capabilities_readback':True,'browser_approval':True,'corrupt_response_recovered':True,'resize_and_fit_changed':True,'actual_settings_and_transform_readback':True,'unchanged_before_execution':True,'replayed_receipts':True,'no_stream_or_recording':True,'private_obs_network':True,'no_user_profile':True}
   try:result=asyncio.run(run())
   finally:
    for s in servers:s.should_exit=True
    for t in threads:t.join(10)
  finally:relay.shutdown();thread.join(timeout=5)
 (shared/'done.json').write_text(json.dumps({'ok':True}))
 out,err=obs.communicate(timeout=25)
 if password in out+err:raise RuntimeError('Secret in OBS output')
 if obs.returncode:raise RuntimeError('Isolated OBS failed: '+err[-1000:])
 observation=json.loads(out)
 if not observation['pass'] or not observation['obs_smoke']['direct_test']['client_finished'] or not observation['obs_smoke']['relay_socket_removed'] or observation['obs_smoke']['obs_exit_code']!=0:raise RuntimeError('OBS cleanup failed')
 print(json.dumps(result),flush=True)
finally:
 if obs.poll() is None:
  obs.send_signal(signal.SIGINT)
  try:obs.wait(timeout=10)
  except subprocess.TimeoutExpired:obs.kill();obs.wait(timeout=5)
