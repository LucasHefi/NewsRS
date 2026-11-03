#!/usr/bin/env python3
"""Check and optionally exercise OBS in a disposable, restricted runtime.

The default, negative-control and app-check modes do not launch OBS. The
explicit OBS modes first run the same checks inside their own sandbox. The
integration mode changes only its synthetic profile and never starts output.
No user profile, portal, sound server, graphics device or host network is
deliberately mounted.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time


CHECK = r'''
import json, os, socket, struct
from pathlib import Path
root=Path('/work/home')
result={
 'uid':os.getuid(),
 'user_home_visible':Path('/home/jolanda').exists(),
 'normal_profile_visible':Path('/home/jolanda/.config/obs-studio').exists(),
 'flatpak_profile_visible':Path('/home/jolanda/.var/app/com.obsproject.Studio/config/obs-studio').exists(),
 'alternate_profile_visible':Path('/var/config/obs-studio').exists(),
 'system_bus_visible':Path('/run/dbus/system_bus_socket').exists(),
 'session_bus_visible':Path('/run/user/0/bus').exists(),
 'document_portal_visible':Path('/run/user/0/doc').exists(),
 'pipewire_visible':any(Path(p).exists() for p in ('/run/user/0/pipewire-0','/run/user/0/pulse/native','/dev/snd')),
 'graphics_device_visible':Path('/dev/dri').exists(),
 'env_leak':any(os.environ.get(x) for x in ('DBUS_SESSION_BUS_ADDRESS','DBUS_SYSTEM_BUS_ADDRESS','WAYLAND_DISPLAY','PULSE_SERVER','PIPEWIRE_REMOTE','PIPEWIRE_RUNTIME_DIR')),
 'home_is_disposable':os.environ.get('HOME')=='/work/home',
 'test_leak_visible':Path('/test-leak').exists(),
 'app_exists':Path('/app/bin/obs').is_file(),
 'mesa_exists':Path('/mesa/lib').is_dir(),
 'display':os.environ.get('DISPLAY'),
}
for path,key in [('/usr', 'runtime_writable'),('/app','application_writable'),('/mesa','mesa_writable'),('/etc','etc_writable')]:
 try:
  fd=os.open(path+'/newsrs-probe-write',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd);result[key]=True
 except OSError: result[key]=False
if os.environ.get('RUN_NEWSRS_INTEGRATION')=='1':
 for path,key in [('/work/backend','backend_writable'),('/work/packages','packages_writable'),('/work/visual','visual_writable')]:
  try:
   fd=os.open(path+'/newsrs-probe-write',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd);result[key]=True
  except OSError:result[key]=False
 result['backend_exists']=Path('/work/backend/newsrs/main.py').is_file()
 result['packages_exist']=Path('/work/packages/fastapi').is_dir()
 result['visual_exists']=all((Path('/work/visual')/name).is_file() for name in ('visual-output.html','visual.js','visual.css'))
(root/'marker').write_text('synthetic')
result['home_writable']=(root/'marker').read_text()=='synthetic'
xdir=Path('/tmp/.X11-unix')
result['x_entries']=sorted(p.name for p in xdir.iterdir())
with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
 s.settimeout(2)
 try:
  s.connect('/tmp/.X11-unix/X87')
  s.sendall(struct.pack('<BBHHHHH',ord('l'),0,11,0,0,0,0))
  reply=s.recv(8);result['private_display_responded']=bool(reply and reply[0]==1)
 except OSError:result['private_display_responded']=False
with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as s:
 s.settimeout(.5);result['host_test_listener_reachable']=s.connect_ex(('127.0.0.1',int(os.environ['TEST_PORT'])))==0
extra=[]
for fd in os.listdir('/proc/self/fd'):
 if int(fd)>2:
  try:extra.append(os.readlink('/proc/self/fd/'+fd))
  except FileNotFoundError:pass
result['extra_fds']=extra
print(json.dumps(result,sort_keys=True))
'''



EXPECTED = {'uid':0,'user_home_visible':False,'normal_profile_visible':False,'flatpak_profile_visible':False,
            'alternate_profile_visible':False,'system_bus_visible':False,'session_bus_visible':False,
            'document_portal_visible':False,'pipewire_visible':False,'graphics_device_visible':False,
            'env_leak':False,'home_is_disposable':True,'test_leak_visible':False,'app_exists':True,'mesa_exists':True,
            'display':':87','runtime_writable':False,'application_writable':False,'mesa_writable':False,'etc_writable':False,
            'home_writable':True,'x_entries':['X87'],'private_display_responded':True,
            'host_test_listener_reachable':False,'extra_fds':[]}

VERSION = r"""
import subprocess
if not all(result.get(k)==value for k,value in EXPECTED.items()): raise SystemExit('Isolation failed; OBS was not launched.')
os.chmod('/work/runtime',0o700)
env=dict(os.environ)
env.update({'XDG_CONFIG_HOME':'/work/home/.config','XDG_DATA_HOME':'/work/home/.local/share',
            'XDG_CACHE_HOME':'/work/home/.cache','QT_QPA_PLATFORM':'xcb','XDG_SESSION_TYPE':'x11',
            '__EGL_VENDOR_LIBRARY_FILENAMES':'/mesa/glvnd/egl_vendor.d/50_mesa.json'})
version=subprocess.run(['/app/bin/obs','--version'],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                       text=True,env=env,close_fds=True,timeout=8)
print(json.dumps({'obs_version_exit_code':version.returncode,'version_stdout':version.stdout[:500],
                  'version_stderr':version.stderr[:500]},sort_keys=True))
"""



APP_CHECK = r"""
import sys
if not all(result.get(k)==value for k,value in EXPECTED.items()): raise SystemExit('Isolation failed; application imports were not attempted.')
sys.path[:0]=['/work/backend','/work/packages']
import fastapi, websockets, sqlalchemy, pydantic
import newsrs.main
print(json.dumps({'app_import_ok':True,'fastapi':fastapi.__version__,'websockets':websockets.__version__,
                  'sqlalchemy':sqlalchemy.__version__,'pydantic':pydantic.__version__},sort_keys=True))
"""


NEWSRS_EXPERIMENT = r"""
import asyncio, base64, hashlib, json, os, secrets, select, struct, subprocess, sys, time, urllib.request, zlib
from pathlib import Path
sys.path[:0]=['/work/backend','/work/backend/tests','/work/packages']
from pytest import MonkeyPatch
from test_obs_scene import fixture_playlist_scene, payload
from newsrs.obs_status import _dictionary, _receive, _send, _token
from websockets.asyncio.client import connect

def red_pixels(data):
 if not data.startswith(b'\x89PNG\r\n\x1a\n'): return None
 pos=8;compressed=bytearray();header=None
 while pos+12<=len(data):
  size=struct.unpack('>I',data[pos:pos+4])[0];kind=data[pos+4:pos+8];chunk=data[pos+8:pos+8+size];pos+=size+12
  if kind==b'IHDR':header=struct.unpack('>IIBBBBB',chunk)
  if kind==b'IDAT':compressed.extend(chunk)
  if kind==b'IEND':break
 if not header:return None
 width,height,depth,kind,_,_,interlace=header
 if width!=64 or height!=36 or depth!=8 or kind not in (2,6) or interlace:return None
 channels=3 if kind==2 else 4;stride=width*channels;raw=zlib.decompress(bytes(compressed));prev=[0]*stride;total=0;offset=0;sums=[0,0,0,0]
 for _ in range(height):
  filt=raw[offset];offset+=1;row=list(raw[offset:offset+stride]);offset+=stride
  if len(row)!=stride:return None
  for i in range(stride):
   left=row[i-channels] if i>=channels else 0;up=prev[i];ul=prev[i-channels] if i>=channels else 0
   if filt==1:value=left
   elif filt==2:value=up
   elif filt==3:value=(left+up)//2
   elif filt==4:
    p=left+up-ul;pa=abs(p-left);pb=abs(p-up);pc=abs(p-ul);value=left if pa<=pb and pa<=pc else up if pb<=pc else ul
   elif filt==0:value=0
   else:return None
   row[i]=(row[i]+value)&255
  total+=sum(1 for i in range(0,stride,channels) if row[i]>180 and row[i+1]<100 and row[i+2]<100)
  for i in range(0,stride,channels):
   for c in range(3):sums[c]+=row[i+c]
   sums[3]+=row[i+3] if channels==4 else 255
  prev=row
 return {'red_pixels':total,'mean_rgba':[round(x/(width*height),2) for x in sums]}

async def observe(port,password,scene_name,input_name):
 async with connect(f'ws://127.0.0.1:{port}',proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
  hello=await _receive(ws);auth=_dictionary(_dictionary(hello.get('d')).get('authentication'))
  token=_token(password,auth['salt'],auth['challenge'])
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':token,'eventSubscriptions':0}})
  if (await _receive(ws)).get('op')!=2:raise RuntimeError('identify')
  async def call(kind,data=None):
   if kind not in ('GetStreamStatus','SetCurrentProgramScene','GetSourceScreenshot','GetSourceActive','GetInputKindList','CreateInput'):raise RuntimeError('request not allowed')
   request={'requestType':kind,'requestId':kind}
   if data is not None:request['requestData']=data
   await _send(ws,{'op':6,'d':request});reply=await _receive(ws)
   body=_dictionary(reply.get('d'));status=_dictionary(body.get('requestStatus'))
   if reply.get('op')!=7 or body.get('requestId')!=kind or status.get('result') is not True:raise RuntimeError('request rejected: '+kind)
   return _dictionary(body.get('responseData',{}))
  if (await call('GetStreamStatus'))['outputActive'] is not False:raise RuntimeError('output active')
  await call('SetCurrentProgramScene',{'sceneName':scene_name})
  active=await call('GetSourceActive',{'sourceName':input_name})
  count=None
  for _ in range(16):
   await asyncio.sleep(.5)
   try:
    screenshot=await call('GetSourceScreenshot',{'sourceName':input_name,'imageFormat':'png','imageWidth':64,'imageHeight':36})
    image=screenshot['imageData'].partition(',')[2];count=red_pixels(base64.b64decode(image,validate=True))
    if count is not None and count['red_pixels']>2000:break
   except (RuntimeError,ValueError,KeyError,zlib.error):pass
  kinds=(await call('GetInputKindList'))['inputKinds']
  color_kind=next((kind for kind in ('color_source_v3','color_source_v2','color_source') if kind in kinds),None)
  color=None
  if color_kind:
   await call('CreateInput',{'sceneName':scene_name,'inputName':'NewsRS synthetic color control','inputKind':color_kind,
              'inputSettings':{'width':640,'height':360,'color':0xff2020f0},'sceneItemEnabled':True})
   await asyncio.sleep(1)
   try:
    image=(await call('GetSourceScreenshot',{'sourceName':'NewsRS synthetic color control','imageFormat':'png','imageWidth':64,'imageHeight':36}))['imageData'].partition(',')[2]
    color=red_pixels(base64.b64decode(image,validate=True))
   except (RuntimeError,ValueError,KeyError,zlib.error):pass
  return {'pixels':count,'browser_active':active.get('videoActive'),'browser_showing':active.get('videoShowing'),
          'color_control':color,'output_active_after':(await call('GetStreamStatus'))['outputActive']}

def png_chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
synthetic=b'\x89PNG\r\n\x1a\n'+png_chunk(b'IHDR',struct.pack('>IIBBBBB',64,36,8,6,0,0,0))+png_chunk(b'IDAT',zlib.compress((b'\x00'+bytes([240,32,32,255])*64)*36))+png_chunk(b'IEND',b'')
decoder_self_test=red_pixels(synthetic)
if not decoder_self_test or decoder_self_test['red_pixels']!=2304:raise RuntimeError('PNG control failed')
config=json.loads(sys.stdin.readline())
root=Path('/work/home/newsrs-synthetic');root.mkdir(mode=0o700)
monkeypatch=MonkeyPatch()
agent=None;bridge=None;visual_token=secrets.token_urlsafe(32)
def ready_line(process):
 ready,_,_=select.select([process.stdout],[],[],10)
 if not ready:raise RuntimeError('service timeout')
 line=process.stdout.readline().strip()
 if not line or visual_token in line:raise RuntimeError('service failed')
 return line
try:
 client, scene, playlist=fixture_playlist_scene(root,monkeypatch)
 image=client.post('/api/v1/visual/assets',content=synthetic,headers={'Content-Type':'application/octet-stream','X-NewsRS-Title':'Synthetic'}).json()
 updated=client.put(f'/api/v1/visual/scenes/{scene}',json={'name':'Syntetická scéna','expected_revision':1,
    'items':[{'asset_id':image['id'],'fit':'cover','duration_seconds':60}]} )
 if updated.status_code!=200:raise RuntimeError('synthetic scene setup failed')
 agent_env=dict(os.environ);agent_env['NEWSRS_AGENT_VISUAL_TOKEN']=visual_token;agent_env['NEWSRS_AGENT_VISUAL_SCENE_ID']=scene
 agent_code="import sys,runpy;sys.path[:0]=['/work/backend','/work/packages'];sys.argv=['newsrs.agent_audio_api','--unix'];runpy.run_module('newsrs.agent_audio_api',run_name='__main__')"
 agent=subprocess.Popen(['/usr/bin/python3','-I','-S','-c',agent_code],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=agent_env,close_fds=True)
 socket_path=ready_line(agent)
 bridge=subprocess.Popen(['/usr/bin/python3','-I','-S','/work/backend/newsrs/sandbox_visual_bridge.py','--socket',socket_path,
                          '--dist','/work/visual','--scene-id',scene,'--allow-local-clients'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,close_fds=True)
 bridge.stdin.write(visual_token+'\n');bridge.stdin.flush();bridge.stdin.close()
 bridge_info=json.loads(ready_line(bridge));page_port=int(bridge_info['url'].split(':')[2].split('/')[0])
 asset_url=f'http://127.0.0.1:{page_port}/api/v1/visual/assets/{image["id"]}/content?cycle=0'
 for attempt in range(30):
  try:
   with urllib.request.urlopen(asset_url,timeout=2) as response:bridge_image=response.read()
   break
  except OSError:
   if attempt==29:raise
   time.sleep(.1)
 bridge_image_matches=hashlib.sha256(bridge_image).digest()==hashlib.sha256(synthetic).digest()
 body=payload(scene,config['port']);body['password']=config['password'];body['page_port']=page_port;body['show_current']=False
 audio=client.post('/api/v1/obs/create-visual-scene',json={**body,'include_playlist_audio':True,'audio_port':19321})
 audio_value=audio.json()
 body=payload(scene,config['port']);body['password']=config['password'];body['page_port']=page_port;body['show_current']=False
 visual=client.post('/api/v1/obs/create-visual-scene',json=body);visual_value=visual.json()
 observed={}
 if visual.status_code==200 and visual_value.get('outcome')=='created':
  try:observed=asyncio.run(asyncio.wait_for(observe(config['port'],config['password'],visual_value['scene_name'],visual_value['input_name']),timeout=15))
  except Exception as error:observed={'observation_error':type(error).__name__}
 setup_ok=(bridge_image_matches and audio.status_code==200 and audio_value.get('outcome')=='audio_unsupported' and visual.status_code==200 and visual_value.get('outcome')=='created')
 pixels=observed.get('pixels') or {};color=observed.get('color_control') or {}
 render_ok=(pixels.get('red_pixels',0)>2000 and color.get('red_pixels',0)>2000 and observed.get('output_active_after') is False)
 print(json.dumps({'ok':setup_ok and render_ok,'setup_ok':setup_ok,'render_ok':render_ok,'audio_outcome':audio_value.get('outcome'),'visual_outcome':visual_value.get('outcome'),
                   'playlist_entries':len(playlist['entries']),'decoder_self_test':decoder_self_test['red_pixels'],
                   'bridge_image_matches':bridge_image_matches,**observed},sort_keys=True))
except Exception as error:
 print(json.dumps({'ok':False,'error_type':type(error).__name__},sort_keys=True))
finally:
 for process in (bridge,agent):
  if process and process.poll() is None:
   process.terminate()
   try:process.wait(timeout=3)
   except subprocess.TimeoutExpired:process.kill();process.wait(timeout=2)
 monkeypatch.undo()

"""


SMOKE = r"""
import signal, subprocess, secrets, time
if not all(result.get(k)==value for k,value in EXPECTED.items()): raise SystemExit('Isolation failed; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_INTEGRATION')=='1' and not (all(result.get(k) is True for k in ('backend_exists','packages_exist','visual_exists')) and all(result.get(k) is False for k in ('backend_writable','packages_writable','visual_writable'))):
 raise SystemExit('Read-only application mounts failed; OBS was not launched.')
os.chmod('/work/runtime',0o700)
env=dict(os.environ)
env.update({'XDG_CONFIG_HOME':'/work/home/.config','XDG_DATA_HOME':'/work/home/.local/share',
            'XDG_CACHE_HOME':'/work/home/.cache','XDG_STATE_HOME':'/work/home/.local/state',
            'QT_QPA_PLATFORM':'xcb','XDG_SESSION_TYPE':'x11','NO_AT_BRIDGE':'1',
            'ALSA_CONFIG_PATH':'/dev/null','PULSE_SERVER':'unix:/work/runtime/no-pulse',
            '__EGL_VENDOR_LIBRARY_FILENAMES':'/mesa/glvnd/egl_vendor.d/50_mesa.json'})
config=Path(env['XDG_CONFIG_HOME'])/'obs-studio/plugin_config/obs-websocket/config.json'
config.parent.mkdir(parents=True,mode=0o700)
if env.get('RUN_BROWSER_SOFTWARE')=='1':
 (Path(env['XDG_CONFIG_HOME'])/'obs-studio/global.ini').write_text('[General]\nBrowserHWAccel=false\n')
with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
 listener.bind(('127.0.0.1',0)); port=listener.getsockname()[1]
password=secrets.token_urlsafe(32)
config.write_text(json.dumps({'first_load':False,'server_enabled':True,'server_port':port,
                              'auth_required':True,'server_password':password,'alerts_enabled':False}))
log=Path('/work/home/obs-test.log')
out={'launched':False,'socket_ready':False,'client_ok':False,'output_active':None,'obs_version':None,
     'websocket_version':None,'log_tail':[]}
with log.open('wb') as logfile:
 process=subprocess.Popen(['/app/bin/obs','--multi','--disable-updater','--only-bundled-plugins','--disable-missing-files-check'],
                          stdin=subprocess.DEVNULL,stdout=logfile,stderr=subprocess.STDOUT,env=env,close_fds=True,start_new_session=True)
 out['launched']=True
 try:
  for _ in range(200):
   if process.poll() is not None:break
   try:
    with socket.create_connection(('127.0.0.1',port),timeout=.1):out['socket_ready']=True;break
   except OSError:time.sleep(.1)
  if out['socket_ready']:
   for _ in range(6):
    client=subprocess.run(['/usr/bin/python3','-I','-S','/work/obs_client.py'],
          input=json.dumps({'port':port,'password':password})+'\n',stdout=subprocess.PIPE,stderr=subprocess.PIPE,
          text=True,env=env,timeout=6,close_fds=True)
    if client.returncode==0 or process.poll() is not None:break
    time.sleep(.5)
   if client.returncode==0 and password not in client.stdout and password not in client.stderr:
    values=json.loads(client.stdout);out.update({'client_ok':True,'output_active':values.get('outputActive'),
      'obs_version':values.get('obsVersion'),'websocket_version':values.get('obsWebSocketVersion'),
      'vst_filters':values.get('vst_filters',[]),'browser_source_available':values.get('browser_source_available'),
      'vlc_source_available':values.get('vlc_source_available'),'scene_count':values.get('scene_count'),
      'ffmpeg_source_available':values.get('ffmpeg_source_available'),'input_count':values.get('input_count')})
    if env.get('RUN_NEWSRS_INTEGRATION')=='1':
     trial=subprocess.run(['/usr/bin/python3','-I','-S','-c',NEWSRS_EXPERIMENT],
           input=json.dumps({'port':port,'password':password})+'\n',stdout=subprocess.PIPE,stderr=subprocess.PIPE,
           text=True,env=env,timeout=30,close_fds=True)
     out['integration_exit_code']=trial.returncode
     if trial.returncode==0 and password not in trial.stdout and password not in trial.stderr:
      out['integration']=json.loads(trial.stdout.splitlines()[-1])
     else:
      out['integration_error']=[line.replace(password,'[redacted]')[:400] for line in trial.stderr.splitlines()[-8:]]
   else:
    out['client_error']=[line.replace(password,'[redacted]')[:400] for line in client.stderr.splitlines()[-5:]]
 finally:
  if process.poll() is None:
   process.send_signal(signal.SIGINT)
   try:process.wait(timeout=4)
   except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
  out['obs_exit_code']=process.returncode
  logfile.flush()
  out['browser_acceleration_log']=[line[:200] for line in log.read_text(errors='replace').splitlines() if 'Browser Hardware Acceleration:' in line][-1:]
  if (out.get('integration',{}).get('pixels') or {}).get('red_pixels') == 0:
   out['browser_diagnostics']=[line.replace(password,'[redacted]')[:400] for line in log.read_text(errors='replace').splitlines() if any(word in line.lower() for word in ('browser','cef','sandbox','opengl','egl','error'))][-25:]
  if not out['client_ok']:
   out['log_tail']=[line.replace(password,'[redacted]')[:400] for line in log.read_text(errors='replace').splitlines()[-20:]]
print(json.dumps(out,sort_keys=True))
"""

def location(ref):
    value = subprocess.check_output(['flatpak', 'info', '--show-location', ref], text=True, timeout=5).strip()
    path = Path(value).resolve(strict=True)
    if not path.is_dir() or not str(path).startswith('/var/lib/flatpak/'):
        raise RuntimeError('Unexpected Flatpak installation path.')
    return path / 'files'


def main():
    if sys.argv[1:] not in ([], ['--negative-control'], ['--obs-version'], ['--obs-smoke'], ['--app-check'], ['--obs-integration'], ['--obs-integration-software']):
        print('Usage: obs_runtime_isolation.py [--negative-control|--obs-version|--obs-smoke|--app-check|--obs-integration|--obs-integration-software]', file=sys.stderr)
        return 2
    negative = sys.argv[1:] == ['--negative-control']
    version = sys.argv[1:] == ['--obs-version']
    software = sys.argv[1:] == ['--obs-integration-software']
    integration = sys.argv[1:] == ['--obs-integration'] or software
    smoke = sys.argv[1:] == ['--obs-smoke'] or integration
    app_check = sys.argv[1:] == ['--app-check']
    app = location('com.obsproject.Studio')
    runtime = location('org.freedesktop.Platform/x86_64/26.08')
    mesa = location('org.freedesktop.Platform.GL.default/x86_64/26.08')
    with tempfile.TemporaryDirectory(prefix='newsrs-obs-runtime-check-') as temporary:
        root = Path(temporary); x11 = root / 'x11'; x11.mkdir(mode=0o700)
        leak = root / 'leak.txt'; leak.write_text('synthetic-test-only')
        display = ['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
                   '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib',
                   '--symlink','usr/lib64','/lib64','--proc','/proc','--dev','/dev','--tmpfs','/tmp',
                   '--bind',str(x11),'/tmp/.X11-unix','--tmpfs','/run','--tmpfs','/home','--tmpfs','/var',
                   '--clearenv','--setenv','PATH','/usr/bin:/bin','--setenv','HOME','/tmp',
                   '--setenv','LIBGL_ALWAYS_SOFTWARE','1','--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa',
                   '--setenv','__EGL_VENDOR_LIBRARY_FILENAMES','/usr/share/glvnd/egl_vendor.d/50_mesa.json',
                   '/usr/bin/Xvfb',':87','-screen','0','640x480x24','-nolisten','tcp','-ac','-noreset']
        server = subprocess.Popen(display, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, close_fds=True)
        try:
            for _ in range(100):
                if (x11/'X87').is_socket(): break
                if server.poll() is not None: raise RuntimeError('Private X server exited.')
                time.sleep(.05)
            else: raise RuntimeError('Private X server did not become ready.')
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as host:
                host.bind(('127.0.0.1',0)); host.listen(2); host.settimeout(2)
                port=host.getsockname()[1]
                with socket.create_connection(('127.0.0.1',port),timeout=2):
                    accepted,_=host.accept();accepted.close()
                cmd=['bwrap','--die-with-parent','--unshare-all','--new-session','--uid','0','--gid','0',
                     '--ro-bind',str(runtime),'/usr','--ro-bind',str(app),'/app','--ro-bind',str(mesa),'/mesa','--symlink','usr/bin','/bin',
                     '--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
                     '--ro-bind',str(runtime/'etc'),'/etc','--proc','/proc','--dev','/dev','--tmpfs','/tmp',
                     '--ro-bind',str(x11),'/tmp/.X11-unix','--tmpfs','/run','--tmpfs','/home','--tmpfs','/var',
                     '--dir','/work','--dir','/work/home','--dir','/work/runtime']
                if negative: cmd += ['--ro-bind',str(leak),'/test-leak']
                if smoke: cmd += ['--ro-bind',str(Path(__file__).resolve().with_name('obs_websocket_probe.py')),'/work/obs_client.py']
                if app_check or integration:
                    project = Path(__file__).resolve().parents[2]
                    cmd += ['--ro-bind',str(project/'backend'),'/work/backend',
                            '--ro-bind',str(project/'.venv/lib/python3.14/site-packages'),'/work/packages']
                if integration: cmd += ['--ro-bind',str(project/'frontend/visual-dist'),'/work/visual']
                cmd += ['--clearenv','--setenv','PATH','/usr/bin:/app/bin','--setenv','HOME','/work/home',
                        '--setenv','XDG_RUNTIME_DIR','/work/runtime','--setenv','DISPLAY',':87',
                        '--setenv','LD_LIBRARY_PATH','/app/lib:/mesa/lib:/usr/lib/x86_64-linux-gnu',
                        '--setenv','LIBGL_DRIVERS_PATH','/mesa/lib/dri','--setenv','LIBGL_ALWAYS_SOFTWARE','1',
                        '--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa',
                        '--setenv','TEST_PORT',str(port),'--setenv','LANG','C.UTF-8']
                if integration: cmd += ['--setenv','RUN_NEWSRS_INTEGRATION','1']
                if software: cmd += ['--setenv','RUN_BROWSER_SOFTWARE','1']
                cmd += ['/usr/bin/python3','-I','-S','-c',CHECK + ('\nEXPECTED=' + repr(EXPECTED) + '\n' + (VERSION if version else APP_CHECK if app_check else ('NEWSRS_EXPERIMENT=' + repr(NEWSRS_EXPERIMENT) + '\n' + SMOKE)) if version or smoke or app_check else '')]
                run=subprocess.run(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                   text=True,timeout=70 if smoke else 15,close_fds=True,check=True)
                lines=run.stdout.splitlines()
                result=json.loads(lines[0])
                if version: result['obs_version']=json.loads(lines[1])
                if smoke: result['obs_smoke']=json.loads(lines[1])
                if app_check: result['app_check']=json.loads(lines[1])
            expected=EXPECTED
            result['pass']=all(result.get(k)==value for k,value in expected.items())
            if negative: result['negative_control_pass']=result['test_leak_visible'] and not result['pass']
            print(json.dumps(result,ensure_ascii=False,sort_keys=True))
            ok = result['negative_control_pass'] if negative else result['pass']
            if version: ok = ok and result['obs_version']['obs_version_exit_code'] == 0
            if smoke: ok = ok and result['obs_smoke']['client_ok'] and result['obs_smoke']['output_active'] is False
            if app_check: ok = ok and result['app_check']['app_import_ok']
            if integration: ok = ok and result['obs_smoke'].get('integration',{}).get('ok') is True
            return 0 if ok else 1
        finally:
            server.terminate()
            try: server.wait(timeout=3)
            except subprocess.TimeoutExpired: server.kill();server.wait(timeout=3)
            if server.stderr: server.stderr.close()


if __name__ == '__main__':
    try: sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f'Isolation check failed: {type(exc).__name__}',file=sys.stderr)
        sys.exit(1)
