"""Measure actual OBS across a restart of the NewsRS application process.

The receiver and OBS run in the same private network namespace with a
throwaway profile, no user account, device, production destination or data.
"""
import contextlib,io,json,subprocess,sys
from pathlib import Path
import obs_runtime_isolation as isolation

control=subprocess.run([sys.executable,str(Path(__file__).with_name('obs_runtime_isolation.py')),'--negative-control'],capture_output=True,text=True,timeout=30,check=True)
if json.loads(control.stdout).get('negative_control_pass') is not True:
 raise SystemExit('Isolation negative control failed; OBS was not launched.')
isolation.NEWSRS_EXPERIMENT=r'''
import asyncio,itertools,json,os,random,select,socket,sqlite3,subprocess,sys,tempfile,time,urllib.request,wave
from datetime import datetime,timezone
from pathlib import Path
from uuid import uuid4
sys.path[:0]=['/work/backend','/work/packages']
from sqlalchemy import text
from sqlalchemy.orm import Session
from websockets.asyncio.client import connect
from newsrs.obs_status import get_snapshot,_send,_receive,_token,_log
from newsrs.obs_metrics import aggregate
from newsrs.migrate import upgrade_database
from newsrs.db import create_sqlite_engine
config=json.loads(sys.stdin.readline())
rng=random.Random(42);video='/work/home/metrics-video.y4m';audio='/work/home/metrics-audio.wav'
with open(video,'wb') as target:
 target.write(b'YUV4MPEG2 W640 H360 F15:1 Ip A0:0 C420jpeg\n')
 for _ in range(45):target.write(b'FRAME\n'+rng.randbytes(640*360*3//2))
with wave.open(audio,'wb') as target:
 target.setnchannels(2);target.setsampwidth(2);target.setframerate(48000);target.writeframes(rng.randbytes(48000*4*3))
async def main():
 async with connect('ws://127.0.0.1:'+str(config['port']),proxy=None,logger=_log) as ws:
  hello=await _receive(ws);auth=hello['d']['authentication']
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(config['password'],auth['salt'],auth['challenge']),'eventSubscriptions':0}})
  assert (await _receive(ws))['op']==2
  async def call(kind,data=None):
   request_id=str(uuid4());request={'requestType':kind,'requestId':request_id}
   if data is not None:request['requestData']=data
   await _send(ws,{'op':6,'d':request});response=await _receive(ws);result=response['d']
   if response['op']!=7 or result['requestId']!=request_id or not result['requestStatus']['result']:raise RuntimeError('OBS request failed: '+kind)
   return result.get('responseData',{})
  assert not (await call('GetStreamStatus'))['outputActive']
  await call('SetVideoSettings',{'baseWidth':640,'baseHeight':360,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
  for section,key,value in [('Output','Mode','Simple'),('SimpleOutput','StreamEncoder','x264'),('SimpleOutput','StreamAudioEncoder','aac'),('SimpleOutput','VBitrate',400),('SimpleOutput','ABitrate',96)]:
   await call('SetProfileParameter',{'parameterCategory':section,'parameterName':key,'parameterValue':str(value)})
  scene=(await call('GetCurrentProgramScene'))['currentProgramSceneName']
  for name,path in [('synthetic video',video),('synthetic audio',audio)]:
   await call('CreateInput',{'sceneName':scene,'inputName':name,'inputKind':'ffmpeg_source','inputSettings':{'is_local_file':True,'local_file':path,'looping':True,'restart_on_activate':True},'sceneItemEnabled':True})
  with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
  receiver=subprocess.Popen(['/usr/bin/ffmpeg','-nostdin','-v','error','-listen','1','-i',f'rtmp://127.0.0.1:{port}/live/newsrs-synthetic','-map','0:v:0','-map','0:a:0','-c','copy','-f','matroska','/work/home/metrics-capture.mkv'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
  broker=None
  try:
   for _ in range(80):
    if receiver.poll() is not None:raise RuntimeError('Receiver exited')
    if any(line.split()[1].endswith(':'+format(port,'04X')) and line.split()[3]=='0A' for line in Path('/proc/net/tcp').read_text().splitlines()[1:]):break
    await asyncio.sleep(.05)
   else:raise RuntimeError('Receiver not ready')
   await call('SetStreamServiceSettings',{'streamServiceType':'rtmp_custom','streamServiceSettings':{'server':f'rtmp://127.0.0.1:{port}/live','key':'newsrs-synthetic'}})
   await call('StartStream');await asyncio.sleep(3)
   def start_broker():
    code="import sys;sys.path[:0]=['/work/backend','/work/packages'];from newsrs.obs_local_broker import main;sys.argv=['broker','--port',sys.argv[1]];raise SystemExit(main())"
    proc=subprocess.Popen([sys.executable,'-I','-S','-c',code,str(config['port'])],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,close_fds=True)
    try:
     proc.stdin.write(config['password']+'\n');proc.stdin.flush();proc.stdin.close()
     if not select.select([proc.stdout],[],[],15)[0]:raise RuntimeError('Broker not ready')
     path=Path(json.loads(proc.stdout.readline())['socket']);assert path.is_socket()
     os.environ['NEWSRS_OBS_BROKER_SOCKET']=str(path);return proc,path
    except Exception:
     if proc.poll() is None:proc.terminate();proc.wait(timeout=10)
     raise
   broker,broker_path=start_broker()
   with tempfile.TemporaryDirectory(prefix='newsrs-active-metrics-') as directory:
    path=Path(directory)/'newsrs.sqlite3';upgrade_database(path);engine=create_sqlite_engine(path)
    app_process=None
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));app_port=sock.getsockname()[1]
    try:
     with Session(engine) as session:
      session.execute(text("INSERT INTO obs_alert_monitor(id,enabled,revision,state) VALUES(1,1,1,'starting')"));session.commit()
     app_env=dict(os.environ);app_env['NEWSRS_DATA_DIR']=directory
     app_code="import sys;sys.path[:0]=['/work/backend','/work/packages'];import uvicorn;uvicorn.run('newsrs.main:app',host='127.0.0.1',port=int(sys.argv[1]),log_level='info',access_log=False,proxy_headers=False)"
     app_logs={};exit_codes=[]
     def start_app():
      logfile=Path('/work/home')/('newsrs-app-'+str(uuid4())+'.log')
      with logfile.open('wb') as output:
       process=subprocess.Popen([sys.executable,'-I','-S','-c',app_code,str(app_port)],env=app_env,stdin=subprocess.DEVNULL,stdout=output,stderr=output,close_fds=True)
      app_logs[process.pid]=logfile
      return process
     async def wait_rows(count,process):
      for _ in range(160):
       if process.poll() is not None:raise RuntimeError('Application stopped unexpectedly')
       with sqlite3.connect(path,timeout=1) as db:
        db.row_factory=sqlite3.Row
        rows=[dict(row) for row in db.execute('SELECT * FROM obs_metric_samples ORDER BY id')]
       if len(rows)>=count:return rows
       await asyncio.sleep(.15)
      raise RuntimeError('Timed out waiting for periodic observations')
     async def stop_app(process):
      process.terminate()
      try:await asyncio.to_thread(process.wait,10)
      except subprocess.TimeoutExpired:process.kill();await asyncio.to_thread(process.wait,3);raise RuntimeError('Application did not stop')
      output=app_logs[process.pid].read_text(errors='replace')
      if process.returncode not in (0,-15) or 'Application shutdown complete.' not in output or 'Finished server process' not in output:raise RuntimeError('Application did not complete graceful shutdown')
      exit_codes.append(process.returncode)
     app_process=start_app();rows=await wait_rows(2,app_process)
     assert len(rows)==2 and all(item['state']=='active' for item in rows)
     assert rows[0]['bitrate_kbps'] is None and rows[1]['bitrate_kbps'] is not None and rows[1]['bitrate_kbps']>0
     assert rows[0]['segment']==rows[1]['segment']
     await stop_app(app_process);app_process=None
     app_process=start_app();rows=await wait_rows(4,app_process)
     assert len(rows)==4 and all(item['state']=='active' and item['fps'] is not None for item in rows)
     assert rows[2]['segment']!=rows[1]['segment'] and rows[2]['bitrate_kbps'] is None
     assert rows[2]['segment']==rows[3]['segment'] and rows[3]['bitrate_kbps'] is not None and rows[3]['bitrate_kbps']>0
     def fetch_history():
      with urllib.request.urlopen(f'http://127.0.0.1:{app_port}/api/v1/obs-metrics?minutes=60&bucket_seconds=60',timeout=5) as response:
       assert response.headers['cache-control']=='private, no-store'
       return json.load(response)
     history=await asyncio.to_thread(fetch_history)
     assert history['retention_days']==7 and len({item['segment'] for item in history['samples']})==2
     await stop_app(app_process);app_process=None
     snapshot=await get_snapshot(config['port'],config['password']);assert snapshot['active'] and not snapshot['reconnecting']
     try:
      summary=aggregate(rows,60);assert any(row['bitrate_kbps'] is not None for row in summary)
      await call('StopStream')
      for _ in range(40):
       if not (await call('GetStreamStatus'))['outputActive']:break
       await asyncio.sleep(.1)
      else:raise RuntimeError('OBS output did not stop')
      try:receiver.communicate(timeout=7)
      except subprocess.TimeoutExpired:raise RuntimeError('Receiver did not stop')
      if receiver.returncode not in (0,1):raise RuntimeError('Receiver failed')
      print(json.dumps({'ok':True,'real_obs':True,'obs_version':snapshot['obs_version'],'samples':len(rows),'app_restarted':True,'app_clean_shutdown':True,'app_shutdown_returncodes':exit_codes,'periodic_observer_used':True,'segments_distinct':True,'history_api_verified':True,'available_bitrate_samples':sum(row['bitrate_kbps'] is not None for row in rows),'fps_available':True,'loopback_receiver':True,'broker_used':True,'stream_stopped':True,'isolated_database':True,'no_user_profile':True}))
     finally:pass
    finally:
     if app_process is not None and app_process.poll() is None:
      app_process.kill();app_process.wait(timeout=3)
     engine.dispose()
  finally:
   if broker is not None and broker.poll() is None:
    broker.terminate();broker.wait(timeout=10)
   if receiver.poll() is None:receiver.kill();receiver.wait(timeout=3)
asyncio.run(main())
'''
sys.argv=[sys.argv[0],'--obs-stream-control']
output=io.StringIO()
with contextlib.redirect_stdout(output):
 code=isolation.main()
raw=output.getvalue();print(raw,end='')
try:
 result=json.loads(raw);smoke=result['obs_smoke'];test=smoke['integration']
 valid=(code==0 and result['pass'] is True and smoke['integration_exit_code']==0 and smoke['obs_exit_code']==0
        and test['ok'] is True and test['real_obs'] is True and test['broker_used'] is True and test['periodic_observer_used'] is True and test['app_restarted'] is True and test['app_clean_shutdown'] is True and test['segments_distinct'] is True and test['history_api_verified'] is True and test['stream_stopped'] is True and test['available_bitrate_samples'] >= 2)
except (KeyError,TypeError,ValueError):valid=False
if not valid:raise SystemExit('Isolated OBS observation was not fully verified.')

