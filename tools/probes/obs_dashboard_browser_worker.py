"""Private-network OBS, local RTMP receiver, metrics broker and browser fixture."""
import asyncio,json,os,random,secrets,select,socket,subprocess,sys,threading,time
from pathlib import Path
from uuid import uuid4
if len(sys.argv)!=3 or sys.argv[1] not in ('--isolated-worker','--isolated-orca-worker'):raise SystemExit('Use isolated launcher')
with_orca=sys.argv[1]=='--isolated-orca-worker'
home=Path('/work/home')
if Path('/home/jolanda').exists() or Path('/dev/snd').exists() or Path('/run/user/1000').exists() or os.environ.get('HOME')!=str(home):raise SystemExit('Unsafe isolation')
with socket.socket() as s:
 s.settimeout(.5)
 if s.connect_ex(('127.0.0.1',int(sys.argv[2])))==0:raise SystemExit('Host network accessible')
sys.path[:0]=['/work/backend','/work/packages']
from newsrs.obs_status import _send,_receive,_token,_log
from websockets.asyncio.client import connect
from newsrs.migrate import upgrade_database
from newsrs.db import create_sqlite_engine
from sqlalchemy import text
from sqlalchemy.orm import Session
import uvicorn

obs=x=broker=receiver=web=orca=None;thread=None;engine=None
try:
 Path('/tmp/.X11-unix').mkdir(mode=0o1777,exist_ok=True)
 x=subprocess.Popen(['/usr/bin/Xvfb',':97','-screen','0','1280x720x24','-nolisten','tcp','-noreset'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
 for _ in range(100):
  if Path('/tmp/.X11-unix/X97').exists():break
  if x.poll() is not None:raise RuntimeError('X server stopped')
  time.sleep(.05)
 else:raise RuntimeError('X server unavailable')
 if with_orca:
  Path('/run/user/0').mkdir(mode=0o700,parents=True,exist_ok=True)
  os.environ.update(DISPLAY=':97',XDG_RUNTIME_DIR='/run/user/0',XDG_CONFIG_HOME=str(home/'.config'),XDG_CACHE_HOME=str(home/'.cache'),XDG_DATA_HOME=str(home/'.local/share'),NO_AT_BRIDGE='0',GTK_MODULES='gail:atk-bridge',PULSE_SERVER='unix:/work/no-pulse',SPEECHD_CMD='/work/no-speech-dispatcher',NEWSRS_A11Y_ISOLATED='1')
  orca=subprocess.Popen(['/usr/bin/orca','--debug-file',str(home/'orca.log')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  time.sleep(3)
  if orca.poll() is not None:raise RuntimeError('Orca stopped')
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
 video=home/'noise.y4m';rng=random.Random(42)
 with video.open('wb') as target:
  target.write(b'YUV4MPEG2 W640 H360 F15:1 Ip A0:0 C420jpeg\n')
  for _ in range(45):target.write(b'FRAME\n'+rng.randbytes(640*360*3//2))
 async def run():
  global broker,receiver,web,thread,engine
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
   for category,key,value in [('Output','Mode','Simple'),('SimpleOutput','StreamEncoder','x264'),('SimpleOutput','VBitrate','400')]:
    await call('SetProfileParameter',{'parameterCategory':category,'parameterName':key,'parameterValue':value})
   scene=(await call('GetCurrentProgramScene'))['currentProgramSceneName']
   await call('CreateInput',{'sceneName':scene,'inputName':'Synthetic noise','inputKind':'ffmpeg_source','inputSettings':{'is_local_file':True,'local_file':str(video),'looping':True,'restart_on_activate':True},'sceneItemEnabled':True})
   with socket.socket() as s:s.bind(('127.0.0.1',0));recv_port=s.getsockname()[1]
   receiver=subprocess.Popen(['/work/ffmpeg','-nostdin','-v','error','-listen','1','-i',f'rtmp://127.0.0.1:{recv_port}/live/synthetic','-map','0:v:0','-c','copy','-f','matroska',str(home/'capture.mkv')],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
   for _ in range(80):
    if receiver.poll() is not None:raise RuntimeError('Receiver stopped')
    if any(line.split()[1].endswith(':'+format(recv_port,'04X')) and line.split()[3]=='0A' for line in Path('/proc/net/tcp').read_text().splitlines()[1:]):break
    await asyncio.sleep(.05)
   else:raise RuntimeError('Receiver unavailable')
   await call('SetStreamServiceSettings',{'streamServiceType':'rtmp_custom','streamServiceSettings':{'server':f'rtmp://127.0.0.1:{recv_port}/live','key':'synthetic'}})
   await call('StartStream');await asyncio.sleep(3)
   assert (await call('GetStreamStatus'))['outputActive']
   code="import sys;sys.path[:0]=['/work/backend','/work/packages'];from newsrs.obs_local_broker import main;sys.argv=['broker','--port',sys.argv[1]];raise SystemExit(main())"
   def start_broker():
    global broker
    process=subprocess.Popen([sys.executable,'-I','-S','-c',code,str(port)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
     process.stdin.write(secret+'\n');process.stdin.flush();process.stdin.close()
     if not select.select([process.stdout],[],[],15)[0]:raise RuntimeError('Broker unavailable')
     path=Path(json.loads(process.stdout.readline())['socket']);assert path.is_socket()
     broker=process;return path
    except Exception:
     if process.poll() is None:process.terminate();process.wait(timeout=10)
     raise
   broker_path=start_broker()
   os.environ['NEWSRS_OBS_BROKER_SOCKET']=str(broker_path)
   data=home/'data';data.mkdir();os.environ['NEWSRS_DATA_DIR']=str(data)
   db=data/'newsrs.sqlite3';upgrade_database(db);engine=create_sqlite_engine(db)
   with Session(engine) as session:
    session.execute(text("INSERT INTO obs_alert_monitor(id,enabled,revision,state) VALUES(1,1,1,'starting')"));session.commit()
   from newsrs.main import app
   from newsrs.local_ui import mount_web
   @app.post('/__test/stop-broker')
   def stop_broker_for_test():
    if broker is None or broker.poll() is not None:raise RuntimeError('Broker already stopped')
    broker.terminate();broker.wait(timeout=10)
    if broker.returncode!=0 or broker_path.exists():raise RuntimeError('Broker did not stop cleanly')
    return {'stopped':True}
   @app.post('/__test/start-broker')
   def start_broker_for_test():
    nonlocal broker_path
    if broker is not None and broker.poll() is None:raise RuntimeError('Broker already running')
    broker_path=start_broker();os.environ['NEWSRS_OBS_BROKER_SOCKET']=str(broker_path)
    return {'started':True}
   with socket.socket() as s:s.bind(('127.0.0.1',0));http_port=s.getsockname()[1]
   origin=f'http://127.0.0.1:{http_port}';app.state.desktop_origin=origin;mount_web(app,Path('/work/frontend'))
   web=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=http_port,log_level='warning',proxy_headers=False,access_log=False))
   thread=threading.Thread(target=web.run,daemon=True);thread.start()
   for _ in range(300):
    if web.started:break
    await asyncio.sleep(.1)
   else:raise RuntimeError('Application unavailable')
   for _ in range(300):
    with Session(engine) as session:
     count=session.execute(text("SELECT count(*) FROM obs_metric_samples WHERE state='active' AND bitrate_kbps>0 AND fps>0")).scalar_one()
    if count:break
    await asyncio.sleep(.2)
   else:raise RuntimeError('No active observations')
   browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/browser.cjs',origin,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
   out,err=await asyncio.wait_for(browser.communicate(),120)
   if browser.returncode:raise RuntimeError('Browser failed: '+err.decode(errors='replace')[-2500:])
   result=json.loads(out);assert result['ok']
   speech_checks={};orca_metric_cells_checked=0
   if with_orca:
    browser=await asyncio.create_subprocess_exec('/usr/bin/node','/work/orca-browser.cjs',origin,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    out,err=await asyncio.wait_for(browser.communicate(),90)
    if browser.returncode:raise RuntimeError('Orca browser failed: '+err.decode(errors='replace')[-2500:])
    orca_result=json.loads(out);assert orca_result['ok']
    orca_metric_cells_checked=len(orca_result['expected_first_row_metrics'])
    if orca.poll() is not None:raise RuntimeError('Orca stopped during browser test')
    orca.terminate();await asyncio.to_thread(orca.wait,timeout=10)
    lines=[line for line in (home/'orca.log').read_text(errors='replace').splitlines() if 'SPEECH OUTPUT:' in line]
    speech_checks={name:any(expected in line for line in lines) for name,expected in [('retry','Načíst historii znovu'),('table','Tabulka naměřených intervalů'),('region','Vodorovně posouvatelná tabulka historie provozu')]}
    speech_checks['real_metric_cells']=all(any(expected in line for line in lines) for expected in orca_result['expected_first_row_metrics'])
    if not all(speech_checks.values()):raise RuntimeError('Orca speech missing: '+str(speech_checks)+'; expected real cells: '+str(orca_result['expected_first_row_metrics'])+'; spoken cells: '+str([line for line in lines if '/' in line][-20:]))
   with Session(engine) as session:
    rows=[dict(row) for row in session.execute(text('SELECT state,segment,bitrate_kbps FROM obs_metric_samples ORDER BY id')).mappings()]
   outage=next(i for i,row in enumerate(rows) if row['state']=='unavailable')
   recovered=[row for row in rows[outage+1:] if row['state']=='active']
   assert len(recovered)>=2 and recovered[0]['bitrate_kbps'] is None and recovered[1]['bitrate_kbps'] is not None
   assert rows[outage-1]['segment']!=rows[outage]['segment']!=recovered[0]['segment'] and rows[outage-1]['segment']!=recovered[0]['segment']
   await call('StopStream')
   for _ in range(80):
    if not (await call('GetStreamStatus'))['outputActive']:break
    await asyncio.sleep(.1)
   else:raise RuntimeError('Stream failed to stop')
   await asyncio.to_thread(receiver.communicate,timeout=10)
   print(json.dumps({**result,'real_system_obs':True,'obs_version':(await call('GetVersion'))['obsVersion'],'first_recovery_bitrate_unknown':True,'recovery_segments_distinct':True,'private_network':True,'synthetic_loopback_rtmp':True,'no_user_profile':True,'stream_stopped':True,'orca_speech_checks':speech_checks,'orca_real_metric_cells_checked':orca_metric_cells_checked}),flush=True)
 asyncio.run(run())
finally:
 if web is not None:web.should_exit=True;thread.join(timeout=10)
 if engine is not None:engine.dispose()
 for process in (broker,receiver,obs,orca,x):
  if process is not None and process.poll() is None:
   process.terminate()
   try:process.wait(timeout=8)
   except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
