#!/usr/bin/env python3
"""Opt-in GPU/NVENC probe in a private OBS runtime; never use a user's profile.

Negative-control mode intentionally exposes a synthetic marker and must stop
before OBS launches. No host network, sound devices, profile or portals are
mounted. Output contains only synthetic media in the disposable namespace.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import time

from obs_runtime_isolation import CHECK, EXPECTED, location

ROOT = Path(__file__).resolve().parents[2]
NVIDIA_RUNTIME = 'org.freedesktop.Platform.GL.nvidia-595-99-02/x86_64/1.4'
DEVICES = ('nvidia0', 'nvidiactl', 'nvidia-uvm')
WINDOW_ANALYSIS = r'''
def measure_tone_windows(samples, rate, end_seconds):
 import math
 window=rate//20
 start=2*rate
 requested_end=end_seconds*rate
 stop=min(len(samples),requested_end)
 cos440=[math.cos(2*math.pi*440*i/rate) for i in range(window)]
 sin440=[math.sin(2*math.pi*440*i/rate) for i in range(window)]
 cos660=[math.cos(2*math.pi*660*i/rate) for i in range(window)]
 sin660=[math.sin(2*math.pi*660*i/rate) for i in range(window)]
 count=quiet=wrong=invalid=0
 minimum_rms=minimum_ratio=None
 for begin in range(start,stop-window+1,window):
  chunk=samples[begin:begin+window]
  if any(not math.isfinite(value) for value in chunk):invalid+=1;count+=1;continue
  rms=math.sqrt(sum(value*value for value in chunk)/window)
  def magnitude(cosine,sine):
   return math.hypot(sum(value*phase for value,phase in zip(chunk,cosine)),
                     sum(value*phase for value,phase in zip(chunk,sine)))/window
  ratio=magnitude(cos440,sin440)/max(magnitude(cos660,sin660),1e-9)
  quiet+=rms<.02;wrong+=ratio<10;count+=1
  minimum_rms=rms if minimum_rms is None else min(minimum_rms,rms)
  minimum_ratio=ratio if minimum_ratio is None else min(minimum_ratio,ratio)
 return {'window_ms':50,'start_seconds':2,'requested_end_seconds':end_seconds,
         'covers_requested_interval':len(samples)>=requested_end,'windows':count,
         'quiet_windows':quiet,'tone_ratio_below_10':wrong,'nonfinite_windows':invalid,
         'minimum_rms':round(minimum_rms,6) if minimum_rms is not None else None,
         'minimum_tone_ratio':round(minimum_ratio,2) if minimum_ratio is not None else None}
'''
GUEST = r'''
import asyncio, base64, hashlib, json, math, os, secrets, signal, socket, stat, struct, subprocess, sys, time, wave
from array import array
from pathlib import Path
valid=all(result.get(k)==v for k,v in EXPECTED.items())
valid=valid and all(stat.S_ISCHR(Path('/dev/'+name).stat().st_mode) for name in ('nvidia0','nvidiactl','nvidia-uvm'))
valid=valid and Path('/nvidia/lib/libcuda.so.1').is_file() and Path('/nvidia/lib/libnvidia-encode.so.1').is_file()
valid=valid and Path('/work/packages/websockets/__init__.py').is_file()
for path in ('/nvidia','/work/packages'):
 try:
  fd=os.open(path+'/newsrs-probe-write',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd);valid=False
 except OSError:pass
if not valid:
 print(json.dumps({'launched':False,'guard_rejected':True}),flush=True)
 raise SystemExit(3)
os.chmod('/work/runtime',0o700)
env=dict(os.environ)
env.update({'XDG_CONFIG_HOME':'/work/home/.config','XDG_DATA_HOME':'/work/home/.local/share',
            'XDG_CACHE_HOME':'/work/home/.cache','XDG_STATE_HOME':'/work/home/.local/state',
            'QT_QPA_PLATFORM':'xcb','XDG_SESSION_TYPE':'x11','NO_AT_BRIDGE':'1',
            'ALSA_CONFIG_PATH':'/dev/null','PULSE_SERVER':'unix:/work/runtime/no-pulse',
            '__EGL_VENDOR_LIBRARY_FILENAMES':'/mesa/glvnd/egl_vendor.d/50_mesa.json'})
config=Path(env['XDG_CONFIG_HOME'])/'obs-studio/plugin_config/obs-websocket/config.json'
config.parent.mkdir(parents=True,mode=0o700)
(Path(env['XDG_CONFIG_HOME'])/'obs-studio/user.ini').write_text('[General]\nFirstRun=true\n')
(Path(env['XDG_CONFIG_HOME'])/'obs-studio/global.ini').write_text('[General]\nBrowserHWAccel=false\n')
output=Path('/work/home/synthetic-recordings');output.mkdir(mode=0o700)
profile=Path(env['XDG_CONFIG_HOME'])/'obs-studio/basic/profiles/Untitled';profile.mkdir(parents=True,mode=0o700)
(profile/'basic.ini').write_text(f'[General]\nName=Untitled\n[Video]\nBaseCX={WIDTH}\nBaseCY={HEIGHT}\nOutputCX={WIDTH}\nOutputCY={HEIGHT}\nFPSType=0\nFPSCommon={FPS}\n[Output]\nMode=Simple\n[SimpleOutput]\nFilePath=/work/home/synthetic-recordings\nRecQuality=Small\nRecEncoder=nvenc\nRecAudioEncoder=aac\nRecTracks=1\nRecFormat2=mkv\n')
with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
 probe.bind(('127.0.0.1',0));port=probe.getsockname()[1]
password=secrets.token_urlsafe(32)
config.write_text(json.dumps({'first_load':False,'server_enabled':True,'server_port':port,
                              'auth_required':True,'server_password':password,'alerts_enabled':False}))
sys.path.insert(0,'/work/packages')
from websockets.asyncio.client import connect
async def observe():
 async with connect(f'ws://127.0.0.1:{port}',proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
  async def recv():return json.loads(await ws.recv())
  hello=await recv();auth=hello['d']['authentication']
  secret=base64.b64encode(hashlib.sha256((password+auth['salt']).encode()).digest()).decode()
  token=base64.b64encode(hashlib.sha256((secret+auth['challenge']).encode()).digest()).decode()
  await ws.send(json.dumps({'op':1,'d':{'rpcVersion':1,'authentication':token,'eventSubscriptions':0}}))
  if (await recv()).get('op')!=2:raise RuntimeError('Authentication failed')
  index=0
  async def call(kind,data=None):
   nonlocal index
   index+=1;request={'requestType':kind,'requestId':str(index)}
   if data is not None:request['requestData']=data
   await ws.send(json.dumps({'op':6,'d':request}))
   while True:
    reply=await recv()
    if reply.get('op')==7 and reply['d'].get('requestId')==str(index):break
   if reply['d']['requestStatus']['result'] is not True:raise RuntimeError(kind+' rejected: '+str(reply['d']['requestStatus']))
   return reply['d'].get('responseData',{})
  # The websocket accepts connections before the OBS frontend is ready.
  # Retry only this read-only readiness request; never repeat mutations.
  for _ in range(80):
   try:stream_status=await call('GetStreamStatus');break
   except RuntimeError as exc:
    if "'code': 207" not in str(exc):raise
    await asyncio.sleep(.25)
  else:raise RuntimeError('OBS frontend did not become ready')
  if stream_status['outputActive'] is not False:raise RuntimeError('Unexpected stream')
  if (await call('GetRecordStatus'))['outputActive'] is not False:raise RuntimeError('Unexpected recording')
  version=await call('GetVersion')
  video=await call('GetVideoSettings')
  if (video.get('outputWidth'),video.get('outputHeight'),video.get('fpsNumerator'),video.get('fpsDenominator'))!=(WIDTH,HEIGHT,FPS,1):raise RuntimeError('Unexpected video settings')
  kinds=(await call('GetInputKindList'))['inputKinds']
  color=next((k for k in ('color_source_v3','color_source_v2','color_source') if k in kinds),None)
  if color is None:raise RuntimeError('Color source unavailable')
  await call('CreateScene',{'sceneName':'NewsRS synthetic GPU scene'})
  await call('CreateInput',{'sceneName':'NewsRS synthetic GPU scene','inputName':'Synthetic color',
       'inputKind':color,'inputSettings':{'width':WIDTH,'height':HEIGHT,'color':4278190335},'sceneItemEnabled':True})
  if 'ffmpeg_source' not in kinds:raise RuntimeError('FFmpeg media source unavailable')
  if SCENE=='motion':
   moving=await call('CreateInput',{'sceneName':'NewsRS synthetic GPU scene','inputName':'Synthetic moving box',
        'inputKind':color,'inputSettings':{'width':WIDTH//3,'height':HEIGHT//3,'color':4294967295},'sceneItemEnabled':True})
   moving_id=moving['sceneItemId']
  tone=Path('/work/home/synthetic-tone.wav')
  with wave.open(str(tone),'wb') as wav:
   wav.setnchannels(2);wav.setsampwidth(2);wav.setframerate(48000)
   wav.writeframes(b''.join(struct.pack('<hh',int(6000*math.sin(2*math.pi*440*i/48000)),
                           int(6000*math.sin(2*math.pi*440*i/48000))) for i in range(96000)))
  await call('CreateInput',{'sceneName':'NewsRS synthetic GPU scene','inputName':'Synthetic 440 Hz tone',
       'inputKind':'ffmpeg_source','inputSettings':{'is_local_file':True,'local_file':str(tone),
       'looping':True,'restart_on_activate':True},'sceneItemEnabled':True})
  await call('SetCurrentProgramScene',{'sceneName':'NewsRS synthetic GPU scene'})
  for section,key,value in [('Output','Mode','Simple'),('SimpleOutput','RecQuality','Small'),
                            ('SimpleOutput','RecEncoder','nvenc'),('SimpleOutput','RecFormat2','mkv')]:
   await call('SetProfileParameter',{'parameterCategory':section,'parameterName':key,'parameterValue':value})
  await call('SetRecordDirectory',{'recordDirectory':str(output)})
  if (await call('GetRecordDirectory'))['recordDirectory']!=str(output):raise RuntimeError('Unexpected output path')
  started=False
  try:
   await call('StartRecord');started=True
   await asyncio.sleep(1)
   first=await call('GetRecordStatus')
   first_time=time.monotonic()
   first_stats=await call('GetStats')
   if first['outputActive'] is not True:raise RuntimeError('Recording did not start')
   if READY_SIGNAL:
    fd=os.open('/work/control/ready',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.close(fd)
   if SCENE=='motion':
    for tick in range(DURATION*2):
     await asyncio.sleep(.5)
     await call('SetSceneItemTransform',{'sceneName':'NewsRS synthetic GPU scene','sceneItemId':moving_id,
          'sceneItemTransform':{'positionX':(tick*(WIDTH//12))%(WIDTH-WIDTH//3),'positionY':HEIGHT//3}})
   else:await asyncio.sleep(DURATION)
   last=await call('GetRecordStatus')
   last_time=time.monotonic()
   last_stats=await call('GetStats')
   if first['outputActive'] is not True or last['outputActive'] is not True:raise RuntimeError('Recording did not stay active')
   if (await call('GetStreamStatus'))['outputActive'] is not False:raise RuntimeError('Unexpected stream')
  finally:
   if started:stopped=await call('StopRecord')
  for _ in range(60):
   if (await call('GetRecordStatus'))['outputActive'] is False:break
   await asyncio.sleep(.1)
  else:raise RuntimeError('Recording did not stop')
  path=Path(stopped['outputPath']).resolve(strict=True)
  if path.parent!=output.resolve() or not path.is_file() or path.stat().st_size>100*1024*1024:raise RuntimeError('Unexpected recording path')
  probe=subprocess.run(['/usr/bin/ffprobe','-v','error','-count_frames','-select_streams','v:0',
      '-show_entries','stream=codec_name,width,height,nb_read_frames','-of','json',str(path)],capture_output=True,text=True,timeout=20,check=True)
  media=json.loads(probe.stdout)['streams'][0]
  if media.get('codec_name')!='h264' or media.get('width')!=WIDTH or media.get('height')!=HEIGHT or int(media.get('nb_read_frames','0'))<int(FPS*DURATION*.7):
   raise RuntimeError('Unexpected recorded video')
  motion_changes=None
  if SCENE=='motion':
   decoded_video=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-i',str(path),'-map','0:v:0',
       '-vf','fps=2,scale=32:18','-frames:v','20','-pix_fmt','rgb24','-f','rawvideo','pipe:1'],
       stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=45,check=True).stdout
   size=32*18*3
   if len(decoded_video)%size:raise RuntimeError('Unexpected decoded video size')
   frames=[decoded_video[i:i+size] for i in range(0,len(decoded_video),size)]
   motion_changes=sum(sum(abs(a-b) for a,b in zip(left,right))/size>2 for left,right in zip(frames,frames[1:]))
   if len(frames)<10 or motion_changes<3:raise RuntimeError('Synthetic motion not confirmed in OBS recording')
  audio_probe=subprocess.run(['/usr/bin/ffprobe','-v','error','-select_streams','a:0',
      '-show_entries','stream=codec_name,sample_rate,channels','-of','json',str(path)],capture_output=True,text=True,timeout=20,check=True)
  streams=json.loads(audio_probe.stdout)['streams']
  if len(streams)!=1 or streams[0].get('codec_name')!='aac':raise RuntimeError('Unexpected recorded audio format')
  decoded=subprocess.run(['/usr/bin/ffmpeg','-v','error','-i',str(path),'-map','0:a:0','-ac','1','-ar','48000',
      '-f','f32le','-'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout
  if len(decoded)<4*48000*3 or len(decoded)>4*48000*(DURATION+12) or len(decoded)%4:raise RuntimeError('Unexpected audio length')
  samples=array('f');samples.frombytes(decoded)
  if sys.byteorder!='little':samples.byteswap()
  windows=measure_tone_windows(samples,48000,DURATION)
  samples=samples[48000:96000]
  rms=math.sqrt(sum(x*x for x in samples)/len(samples))
  def magnitude(hz):
   real=imag=0.0
   for i,x in enumerate(samples):
    phase=2*math.pi*hz*i/48000;real+=x*math.cos(phase);imag+=x*math.sin(phase)
   return math.hypot(real,imag)/len(samples)
  ratio=magnitude(440)/max(magnitude(660),1e-9)
  if not math.isfinite(rms) or rms<0.02 or not math.isfinite(ratio) or ratio<10:
   raise RuntimeError('Synthetic audio not confirmed')
  counters={}
  for key in ('outputSkippedFrames','outputTotalFrames','renderSkippedFrames','renderTotalFrames'):
   a,b=first_stats.get(key),last_stats.get(key)
   counters[key]=b-a if type(a)==int and type(b)==int and 0<=a<=b else None
  return {'obs_version':version['obsVersion'],'recording_active':True,'recording_stopped':True,
          'audio':{'codec':streams[0]['codec_name'],'samples':len(decoded)//4,'sample_rate':48000,
                   'rms':round(rms,6),'tone_to_control_ratio':round(ratio,2),'window_analysis':windows},
          'stream_active':False,'video':media,'recording_bytes':path.stat().st_size,
          'video_settings':video,'scene':SCENE,'motion_frame_changes':motion_changes,'obs_frame_counter_deltas':counters,
          'active_initial_monotonic':first_time,'active_later_monotonic':last_time}
log=Path('/work/home/obs-test.log');out={'launched':False,'guard_rejected':False,'ok':False}
with log.open('wb') as logfile:
 process=subprocess.Popen(['/app/bin/obs','--multi','--disable-updater','--only-bundled-plugins','--disable-missing-files-check'],
                          stdin=subprocess.DEVNULL,stdout=logfile,stderr=subprocess.STDOUT,env=env,close_fds=True,start_new_session=True)
 out['launched']=True
 try:
  for _ in range(200):
   if process.poll() is not None:raise RuntimeError('OBS exited early')
   try:
    with socket.create_connection(('127.0.0.1',port),timeout=.1):break
   except OSError:time.sleep(.1)
  else:raise RuntimeError('Websocket unavailable')
  for attempt in range(8):
   try:out['recording']=asyncio.run(observe());break
   except (OSError,ConnectionError):
    if attempt==7:raise
    time.sleep(.5)
 except Exception as exc:
  out['error']=(type(exc).__name__+': '+str(exc)).replace(password,'[redacted]')[:500]
 finally:
  if process.poll() is None:
   process.send_signal(signal.SIGINT)
   try:process.wait(timeout=5)
   except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
  out['obs_exit_code']=process.returncode
  logfile.flush()
  lines=log.read_text(errors='replace').splitlines()
  out['encoder_log']=[line.replace(password,'[redacted]')[:400] for line in lines if any(x in line.lower() for x in ('nvenc','encoder','recording','cuda','failed','error'))][-50:]
  if 'recording' not in out:
   out['log_tail']=[line.replace(password,'[redacted]')[:400] for line in lines[-40:]]
  out['nvenc_session_initialized']=any("[obs-nvenc: 'simple_video_recording'] settings:" in line for line in lines)
  out['cuda_gl_interop_failed']=any('Failed to get a CUDA device for the current OpenGL context' in line for line in lines)
  out['ok']='recording' in out and process.returncode==0 and out['nvenc_session_initialized']
print(json.dumps(out,sort_keys=True),flush=True)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--negative-control', action='store_true')
    group.add_argument('--run-synthetic-nvenc', action='store_true')
    parser.add_argument('--profile', choices=('360p30','1080p30'), default='360p30')
    parser.add_argument('--scene', choices=('static','motion'), default='static')
    parser.add_argument('--observe-seconds', type=int, choices=range(4,121), default=4)
    parser.add_argument('--ready-directory', type=Path, help='Private empty temporary directory for a recording-ready signal.')
    args = parser.parse_args()
    ready_dir = None
    if args.ready_directory is not None:
        ready_dir = args.ready_directory.resolve(strict=True)
        info = ready_dir.stat()
        if (not args.run_synthetic_nvenc or ready_dir.parent != Path(tempfile.gettempdir()).resolve()
                or not ready_dir.name.startswith('newsrs-obs-sync-') or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid() or info.st_mode & 0o077 or any(ready_dir.iterdir())):
            parser.error('Ready directory must be a private, empty test directory under the temporary directory.')
    width,height,fps = (640,360,30) if args.profile == '360p30' else (1920,1080,30)
    if args.run_synthetic_nvenc:
        control = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--negative-control'],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True, timeout=30, check=True)
        if json.loads(control.stdout).get('negative_control_pass') is not True:
            raise RuntimeError('Isolation negative control failed; OBS was not launched.')
    app, runtime, mesa, nvidia = (location(ref) for ref in ('com.obsproject.Studio',
        'org.freedesktop.Platform/x86_64/26.08', 'org.freedesktop.Platform.GL.default/x86_64/26.08', NVIDIA_RUNTIME))
    for device in DEVICES:
        if not stat.S_ISCHR((Path('/dev') / device).stat().st_mode):
            raise RuntimeError('Expected GPU character device is unavailable.')
    packages = ROOT / '.venv/lib/python3.14/site-packages'
    if not (packages / 'websockets/__init__.py').is_file():raise RuntimeError('Missing test WebSocket dependency.')
    with tempfile.TemporaryDirectory(prefix='newsrs-obs-nvenc-') as temporary:
        root = Path(temporary); x11 = root / 'x11'; x11.mkdir(mode=0o700)
        leak = root / 'leak'; leak.write_text('synthetic marker')
        display = ['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
                   '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib',
                   '--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev','--tmpfs','/tmp',
                   '--bind',str(x11),'/tmp/.X11-unix','--tmpfs','/run','--tmpfs','/home','--tmpfs','/var',
                   '--clearenv','--setenv','PATH','/usr/bin:/bin','--setenv','HOME','/tmp',
                   '--setenv','LIBGL_ALWAYS_SOFTWARE','1','--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa',
                   '--setenv','__EGL_VENDOR_LIBRARY_FILENAMES','/usr/share/glvnd/egl_vendor.d/50_mesa.json',
                   '/usr/bin/Xvfb',':87','-screen','0','640x480x24','-nolisten','tcp','-ac','-noreset']
        server = subprocess.Popen(display,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,close_fds=True)
        try:
            for _ in range(100):
                if (x11/'X87').is_socket():break
                if server.poll() is not None:raise RuntimeError('Private X server exited.')
                time.sleep(.05)
            else:raise RuntimeError('Private X server did not start.')
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as host:
                host.bind(('127.0.0.1',0));host.listen(2);host.settimeout(2)
                port=host.getsockname()[1]
                with socket.create_connection(('127.0.0.1',port),timeout=2):accepted,_=host.accept();accepted.close()
                cmd=['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
                     '--ro-bind',str(runtime),'/usr','--ro-bind',str(app),'/app','--ro-bind',str(mesa),'/mesa',
                     '--ro-bind',str(nvidia),'/nvidia','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib',
                     '--symlink','usr/lib64','/lib64','--ro-bind',str(runtime/'etc'),'/etc','--proc','/proc','--dev','/dev']
                for device in DEVICES:cmd += ['--dev-bind','/dev/'+device,'/dev/'+device]
                cmd += ['--tmpfs','/tmp','--ro-bind',str(x11),'/tmp/.X11-unix','--tmpfs','/run','--tmpfs','/home',
                        '--tmpfs','/var','--dir','/work','--dir','/work/home','--dir','/work/runtime',
                        '--ro-bind',str(packages),'/work/packages']
                if ready_dir is not None:cmd += ['--bind',str(ready_dir),'/work/control']
                if args.negative_control:cmd += ['--ro-bind',str(leak),'/test-leak']
                cmd += ['--clearenv','--setenv','PATH','/usr/bin:/app/bin','--setenv','HOME','/work/home',
                        '--setenv','XDG_RUNTIME_DIR','/work/runtime','--setenv','DISPLAY',':87',
                        '--setenv','LD_LIBRARY_PATH','/app/lib:/mesa/lib:/nvidia/lib:/usr/lib/x86_64-linux-gnu',
                        '--setenv','LIBGL_DRIVERS_PATH','/mesa/lib/dri','--setenv','LIBGL_ALWAYS_SOFTWARE','1',
                        '--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa','--setenv','TEST_PORT',str(port),
                        '--setenv','LANG','C.UTF-8','/usr/bin/python3','-I','-S','-c',CHECK+'\nEXPECTED='+repr(EXPECTED)+f'\nWIDTH={width}\nHEIGHT={height}\nFPS={fps}\nDURATION={args.observe_seconds}\nSCENE={args.scene!r}\nREADY_SIGNAL={ready_dir is not None}\n'+WINDOW_ANALYSIS+GUEST]
                trial=subprocess.run(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                     text=True,timeout=max(95,args.observe_seconds+65),check=False,close_fds=True)
                lines=trial.stdout.splitlines()
                if len(lines)<2:raise RuntimeError('Probe did not return isolation evidence: '+trial.stderr[-600:])
                isolation, observation = map(json.loads,lines[-2:])
                negative_ok=(args.negative_control and isolation.get('test_leak_visible') is True
                             and observation.get('guard_rejected') is True and observation.get('launched') is False
                             and trial.returncode==3)
                if args.negative_control:
                    print(json.dumps({'negative_control_pass':negative_ok,'obs_launched':observation.get('launched')}))
                    return 0 if negative_ok else 1
                isolation_ok=all(isolation.get(k)==value for k,value in EXPECTED.items())
                print(json.dumps({'negative_control_pass':True,'isolation_pass':isolation_ok,'gpu_devices':list(DEVICES),
                                  'test':observation,'guest_exit_code':trial.returncode},indent=2))
                return 0 if isolation_ok and observation.get('ok') and trial.returncode==0 else 1
        finally:
            server.terminate()
            try:server.wait(timeout=3)
            except subprocess.TimeoutExpired:server.kill();server.wait(timeout=3)
            if server.stderr:server.stderr.close()


if __name__ == '__main__':
    sys.exit(main())
