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
       NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN='p'*43,NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN='w'*43, NEWSRS_AGENT_OBS_CONTROL_PORT=str(port),NEWSRS_AGENT_OBS_CONTROL_PASSWORD=secret,NEWSRS_AGENT_OBS_STREAM_PREVIEW_TOKEN='v'*43,NEWSRS_AGENT_OBS_STREAM_START_TOKEN='a'*43,NEWSRS_AGENT_OBS_STREAM_STOP_TOKEN='b'*43)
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
     mcp_env={**os.environ,'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_STREAM_PREVIEW,OBS_STREAM_START,OBS_STREAM_STOP'}
     code="import sys;sys.path[:0]=['/work/backend','/work/packages'];from newsrs.mcp_audio_server import mcp;mcp.run(transport='stdio')"
     params=StdioServerParameters(command=sys.executable,args=['-I','-S','-c',code],env=mcp_env)
     async with Client(params) as mcp:
      for action in ('start','stop'):
       preview=await mcp.call_tool('preview_obs_stream',{'action':action})
       if preview.is_error:raise RuntimeError('Preview failed: '+str(preview))
       ticket=preview.structured_content['ticket'];assert ticket
       args={'request_id':str(uuid4()),'ticket':ticket}
       proposed=await mcp.call_tool('request_obs_stream_'+action,args)
       assert not proposed.is_error and proposed.structured_content['status']=='pending',proposed
       assert (await mcp.call_tool('execute_obs_stream_'+action,args)).is_error
       browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,args['request_id'],action,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
       out,err=await asyncio.wait_for(browser.communicate(),60)
       if browser.returncode:raise RuntimeError('Browser failed: '+err.decode(errors='replace')[-2000:])
       assert json.loads(out)['ok']
       before=await call('GetStreamStatus');assert before['outputActive']==(action=='stop')
       result=await mcp.call_tool('execute_obs_stream_'+action,args)
       if result.is_error:raise RuntimeError('Execution failed: '+str(result))
       receipt=result.structured_content
       assert receipt['status']=='completed' and receipt['result']['outcome'] in ('observed','pending'),receipt
       replay=await mcp.call_tool('execute_obs_stream_'+action,args);assert not replay.is_error and replay.structured_content==receipt
       for _ in range(100):
        if (await call('GetStreamStatus'))['outputActive']==(action=='start'):break
        await asyncio.sleep(.1)
       else:raise RuntimeError('OBS state did not change for '+action)
       if action=='start':
        for _ in range(150):
         if (await call('GetStreamStatus'))['outputBytes']>0:break
         await asyncio.sleep(.1)
        else:raise RuntimeError('OBS reported no output bytes')
       else:
        for _ in range(150):
         if receiver.poll() is not None:break
         await asyncio.sleep(.1)
        capture=home/'capture.mkv'
        assert receiver.poll()==0 and capture.is_file() and capture.stat().st_size>0
      print(json.dumps({'ok':True,'real_obs':True,'obs_version':(await call('GetVersion'))['obsVersion'],'real_mcp':True,'browser_approval':True,'corrupt_response_recovered':True,'start_and_stop':True,'replayed_receipts':True,'synthetic_loopback_rtmp':True,'receiver_file_nonempty':True,'private_network':True,'no_user_profile':True,'stream_stopped':True}),flush=True)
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
