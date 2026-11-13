"""Measure actual OBS samples during a synthetic, isolated loopback stream.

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
import asyncio,json,random,socket,subprocess,sys,tempfile,time,wave
from datetime import datetime,timezone
from pathlib import Path
from uuid import uuid4
sys.path[:0]=['/work/backend','/work/packages']
from sqlalchemy import text
from sqlalchemy.orm import Session
from websockets.asyncio.client import connect
from newsrs.obs_status import get_snapshot,_send,_receive,_token,_log
from newsrs.obs_metrics import Sampler,record,aggregate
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
  try:
   for _ in range(80):
    if receiver.poll() is not None:raise RuntimeError('Receiver exited')
    if any(line.split()[1].endswith(':'+format(port,'04X')) and line.split()[3]=='0A' for line in Path('/proc/net/tcp').read_text().splitlines()[1:]):break
    await asyncio.sleep(.05)
   else:raise RuntimeError('Receiver not ready')
   await call('SetStreamServiceSettings',{'streamServiceType':'rtmp_custom','streamServiceSettings':{'server':f'rtmp://127.0.0.1:{port}/live','key':'newsrs-synthetic'}})
   await call('StartStream');await asyncio.sleep(3)
   with tempfile.TemporaryDirectory(prefix='newsrs-active-metrics-') as directory:
    path=Path(directory)/'newsrs.sqlite3';upgrade_database(path);engine=create_sqlite_engine(path)
    try:
     with Session(engine) as session:
      session.execute(text("INSERT INTO obs_alert_monitor(id,enabled,revision,state) VALUES(1,1,1,'starting')"));session.commit()
      sampler=Sampler()
      for _ in range(3):
       snapshot=await get_snapshot(config['port'],config['password']);assert snapshot['active'] and not snapshot['reconnecting']
       now=datetime.now(timezone.utc);sample=sampler.sample(snapshot,None,now,time.monotonic());assert record(session,1,sample,now)
       await asyncio.sleep(2)
      rows=[dict(row) for row in session.execute(text('SELECT * FROM obs_metric_samples ORDER BY observed_at,id')).mappings()]
      assert len(rows)==3 and rows[0]['bitrate_kbps'] is None
      assert all(row['state']=='active' and row['fps'] is not None for row in rows)
      assert all(row['bitrate_kbps'] is not None and row['bitrate_kbps']>0 and row['frames_delta'] is not None for row in rows[1:])
      summary=aggregate(rows,60);assert any(row['bitrate_kbps'] is not None for row in summary)
      await call('StopStream')
      for _ in range(40):
       if not (await call('GetStreamStatus'))['outputActive']:break
       await asyncio.sleep(.1)
      else:raise RuntimeError('OBS output did not stop')
      try:receiver.communicate(timeout=7)
      except subprocess.TimeoutExpired:raise RuntimeError('Receiver did not stop')
      if receiver.returncode not in (0,1):raise RuntimeError('Receiver failed')
      print(json.dumps({'ok':True,'real_obs':True,'obs_version':snapshot['obs_version'],'samples':len(rows),'available_bitrate_samples':sum(row['bitrate_kbps'] is not None for row in rows),'fps_available':True,'frame_deltas_available':True,'loopback_receiver':True,'stream_stopped':True,'isolated_database':True,'no_user_profile':True}))
    finally:engine.dispose()
  finally:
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
        and test['ok'] is True and test['real_obs'] is True and test['stream_stopped'] is True and test['available_bitrate_samples'] >= 2)
except (KeyError,TypeError,ValueError):valid=False
if not valid:raise SystemExit('Isolated OBS observation was not fully verified.')

