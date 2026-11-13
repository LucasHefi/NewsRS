#!/usr/bin/env python3
"""Check and optionally exercise OBS in a disposable, restricted runtime.

The default, negative-control and app-check modes do not launch OBS. The
explicit OBS modes first run the same checks inside their own sandbox. The
integration mode changes only its synthetic profile and never starts output.
Explicit audio modes additionally record synthetic media to the disposable
profile. Explicit AV stream modes use a loopback receiver inside the isolated
network. No user profile, portal, sound server, graphics device or host network
is deliberately mounted.
"""
import json
import hashlib
import os
from pathlib import Path
import stat
import socket
import subprocess
import sys
import tempfile
import time


CHECK = r'''
import hashlib, json, os, socket, stat, struct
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
if os.environ.get('RUN_NEWSRS_INTEGRATION')=='1' or os.environ.get('RUN_NEWSRS_BROKER')=='1':
 mounts=[('/work/backend','backend_writable'),('/work/packages','packages_writable')]
 if os.environ.get('RUN_NEWSRS_INTEGRATION')=='1':mounts.append(('/work/visual','visual_writable'))
 for path,key in mounts:
  try:
   fd=os.open(path+'/newsrs-probe-write',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd);result[key]=True
  except OSError:result[key]=False
 result['backend_exists']=Path('/work/backend/newsrs/main.py').is_file()
 result['packages_exist']=Path('/work/packages/fastapi').is_dir()
 if os.environ.get('RUN_NEWSRS_INTEGRATION')=='1':
  result['visual_exists']=all((Path('/work/visual')/name).is_file() for name in ('visual-output.html','visual.js','visual.css'))
if os.environ.get('RUN_NEWSRS_VST')=='1' or os.environ.get('RUN_NEWSRS_DIRECT_VST_DIALOG')=='1':
 expected={'compressor-stereo.so':'95db3c8770ee71ab7bb568fc6c320da48320fadef995c3d2f14521bd855fc863',
           'liblsp-plugins-vst2.so':'36ee44f71d06b28e737c6f4dc882ec4a96f40c78689fff766800748d4ea68a17'}
 checks=[]
 for name,digest in expected.items():
  path=Path('/work/vst')/name
  try:
   info=path.lstat()
   valid=stat.S_ISREG(info.st_mode) and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest()==digest
   try:fd=os.open(path,os.O_WRONLY);os.close(fd);readonly=False
   except OSError:readonly=True
   checks.append(valid and readonly)
  except OSError:checks.append(False)
 result['vst_mounts_valid']=all(checks)
if os.environ.get('RUN_NEWSRS_PIPELINE')=='1':
 path=Path('/work/pipeline')
 result['pipeline_files_expected']=sorted(p.name for p in path.iterdir())==['audio.wav','meta.json','newsrs.sqlite3']
 try:
  fd=os.open(str(path/'newsrs.sqlite3'),os.O_WRONLY);os.close(fd);result['pipeline_writable']=True
 except OSError:result['pipeline_writable']=False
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
import asyncio, base64, hashlib, json, math, os, secrets, select, shutil, socket, struct, subprocess, sys, time, urllib.request, wave, zlib
from pathlib import Path
sys.path[:0]=['/work','/work/backend','/work/backend/tests','/work/packages']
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
 channels=3 if kind==2 else 4;stride=width*channels;raw=zlib.decompress(bytes(compressed));prev=[0]*stride;total=0;offset=0;sums=[0,0,0,0];white=[0,0]
 for y in range(height):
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
   if row[i]>210 and row[i+1]>210 and row[i+2]>210:
    x=i//channels
    if x<32 and y<18:white[0]+=1
    if x>=32 and y>=18:white[1]+=1
   for c in range(3):sums[c]+=row[i+c]
   sums[3]+=row[i+3] if channels==4 else 255
  prev=row
 return {'red_pixels':total,'mean_rgba':[round(x/(width*height),2) for x in sums], 'white_upper_left':white[0], 'white_lower_right':white[1]}

async def observe_text_layers(port,password,input_name,client,scene,image):
 async with connect(f'ws://127.0.0.1:{port}',proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
  hello=await _receive(ws);auth=_dictionary(_dictionary(hello.get('d')).get('authentication'))
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(password,auth['salt'],auth['challenge']),'eventSubscriptions':0}})
  if (await _receive(ws)).get('op')!=2:raise RuntimeError('text observation identify')
  async def sample():
   await _send(ws,{'op':6,'d':{'requestType':'GetSourceScreenshot','requestId':'text','requestData':{'sourceName':input_name,'imageFormat':'png','imageWidth':64,'imageHeight':36}}})
   reply=await _receive(ws);body=_dictionary(reply.get('d'))
   if reply.get('op')!=7 or body.get('requestId')!='text' or not _dictionary(body.get('requestStatus')).get('result'):raise RuntimeError('text screenshot rejected')
   encoded=_dictionary(body.get('responseData')).get('imageData','').partition(',')[2]
   return red_pixels(base64.b64decode(encoded,validate=True))
  def update(revision,layers):
   response=client.put(f'/api/v1/visual/scenes/{scene}',json={'name':'Syntetická scéna','expected_revision':revision,
    'items':[{'asset_id':image['id'],'fit':'cover','duration_seconds':60}], 'text_layers':layers})
   if response.status_code!=200:raise RuntimeError('synthetic text scene update failed')
  async def wait_for(predicate):
   for _ in range(30):
    await asyncio.sleep(.5)
    result=await sample()
    if result and predicate(result):return result
   raise RuntimeError('OBS browser did not render the expected text change')
  baseline=await sample()
  if not baseline or baseline['red_pixels']<2200 or baseline['white_upper_left'] or baseline['white_lower_right']:raise RuntimeError('text baseline is not red')
  layer={'content':'MMMM','x_percent':5,'y_percent':8,'width_percent':40,'size_percent':12,'background':'none','color':'#FFFFFF'}
  update(2,[layer])
  first=await wait_for(lambda p:p['white_upper_left']>=5 and p['white_lower_right']==0)
  update(3,[dict(layer,x_percent=55,y_percent=60)])
  moved=await wait_for(lambda p:p['white_upper_left']==0 and p['white_lower_right']>=5)
  update(4,[])
  cleared=await wait_for(lambda p:p['red_pixels']>=2200 and p['white_upper_left']==0 and p['white_lower_right']==0)
  return {'baseline':baseline,'first':first,'moved':moved,'cleared':cleared,'text_recognition_performed':False}

async def observe(port,password,scene_name,input_name,audio_url=None,product_audio_name=None):
 async with connect(f'ws://127.0.0.1:{port}',proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
  hello=await _receive(ws);auth=_dictionary(_dictionary(hello.get('d')).get('authentication'))
  token=_token(password,auth['salt'],auth['challenge'])
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':token,'eventSubscriptions':0}})
  if (await _receive(ws)).get('op')!=2:raise RuntimeError('identify')
  async def call(kind,data=None):
   allowed=('GetStreamStatus','GetVideoSettings','SetCurrentProgramScene','GetSourceScreenshot','GetSourceActive','GetInputKindList','CreateInput')
   audio_allowed=('GetRecordStatus','SetVideoSettings','SetProfileParameter','SetRecordDirectory','GetRecordDirectory','StartRecord','StopRecord','GetMediaInputStatus','SetSceneItemEnabled','GetSceneItemId')
   vst_allowed=('CreateSourceFilter','GetSourceFilter','SetSourceFilterEnabled')
   if kind not in allowed and not (audio_url and kind in audio_allowed) and not (audio_url and os.environ.get('RUN_NEWSRS_VST')=='1' and kind in vst_allowed):raise RuntimeError('request not allowed')
   request={'requestType':kind,'requestId':kind}
   if data is not None:request['requestData']=data
   await _send(ws,{'op':6,'d':request});reply=await _receive(ws)
   body=_dictionary(reply.get('d'));status=_dictionary(body.get('requestStatus'))
   if reply.get('op')!=7 or body.get('requestId')!=kind or status.get('result') is not True:raise RuntimeError('request rejected: '+kind)
   return _dictionary(body.get('responseData',{}))
  if (await call('GetStreamStatus'))['outputActive'] is not False:raise RuntimeError('output active')
  video=await call('GetVideoSettings')
  if os.environ.get('RUN_NEWSRS_AV_STREAM')!='1':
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
  audio_result=None
  if audio_url:
   audio_result=await record_synthetic_audio(call,scene_name,audio_url,kinds,product_audio_name,input_name)
  return {'pixels':count,'browser_active':active.get('videoActive'),'browser_showing':active.get('videoShowing'),
          'video_before':{key:video[key] for key in ('outputWidth','outputHeight','fpsNumerator','fpsDenominator')},
          'color_control':color,'audio_recording':audio_result,'output_active_after':(await call('GetStreamStatus'))['outputActive']}

async def record_synthetic_audio(call,scene_name,audio_url,kinds,product_audio_name,visual_name):
 global audio_activation,product_revoked_status,product_append_result,live_source_control
 if 'ffmpeg_source' not in kinds:raise RuntimeError('FFmpeg source unavailable')
 if (await call('GetStreamStatus'))['outputActive'] is not False or (await call('GetRecordStatus'))['outputActive'] is not False:raise RuntimeError('output unexpectedly active')
 output=Path('/work/home/synthetic-recordings');output.mkdir(mode=0o700,exist_ok=True)
 await call('SetVideoSettings',{'baseWidth':640,'baseHeight':360,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
 for section,parameter,value in [('Output','Mode','Simple'),('SimpleOutput','RecQuality','Small'),('SimpleOutput','RecEncoder','x264'),('SimpleOutput','RecFormat2','mkv')]:
  await call('SetProfileParameter',{'parameterCategory':section,'parameterName':parameter,'parameterValue':value})
 await call('SetRecordDirectory',{'recordDirectory':str(output)})
 directory=(await call('GetRecordDirectory')).get('recordDirectory')
 if directory!=str(output):raise RuntimeError('record directory mismatch')
 playlist_test=os.environ.get('RUN_NEWSRS_AUDIO_PLAYLIST')=='1'
 settings={'is_local_file':False,'input':audio_url,'restart_on_activate':True,'close_when_inactive':True}
 if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1':
  settings['input_format']='mpegts'
  settings['ffmpeg_options']='probesize=32768 analyzeduration=0'
 elif playlist_test:
  settings['input_format']='hls'
  if os.environ.get('RUN_NEWSRS_AUDIO_HLS_TS')!='1':settings['ffmpeg_options']='allowed_extensions=wav extension_picky=0'
 source_name=product_audio_name or 'NewsRS synthetic tone'
 if product_audio_name:source=await call('GetSceneItemId',{'sceneName':scene_name,'sourceName':source_name})
 else:
  source=await call('CreateInput',{'sceneName':scene_name,'inputName':source_name,'inputKind':'ffmpeg_source',
              'inputSettings':settings,'sceneItemEnabled':False})
 title_test=os.environ.get('RUN_NEWSRS_AUDIO_LIVE_TITLE')=='1';title_result=None
 async def visual_pixels():
  image=(await call('GetSourceScreenshot',{'sourceName':visual_name,'imageFormat':'png','imageWidth':64,'imageHeight':36}))['imageData'].partition(',')[2]
  return red_pixels(base64.b64decode(image,validate=True))['red_pixels']
 baseline_pixels=await visual_pixels() if title_test else None
 vst_test=os.environ.get('RUN_NEWSRS_VST')=='1';vst_info=None
 if vst_test:
  await call('CreateSourceFilter',{'sourceName':source_name,'filterName':'NewsRS synthetic VST2','filterKind':'vst_filter',
             'filterSettings':{'plugin_path':'/work/vst/compressor-stereo.so'}})
  vst_info=await call('GetSourceFilter',{'sourceName':source_name,'filterName':'NewsRS synthetic VST2'})
  if vst_info.get('filterKind')!='vst_filter' or (vst_info.get('filterSettings') or {}).get('plugin_path')!='/work/vst/compressor-stereo.so':raise RuntimeError('unexpected VST filter')
  async def set_vst(enabled):
   if os.environ.get('RUN_NEWSRS_VST_MANAGED')!='1':
    await call('SetSourceFilterEnabled',{'sourceName':source_name,'filterName':'NewsRS synthetic VST2','filterEnabled':enabled});return
   credentials={'port':config['port'],'password':config['password'],'source_name':source_name}
   response=client.post('/api/v1/obs/vst/inspect',json=credentials)
   if response.status_code!=200:raise RuntimeError('VST inspect failed: '+str(response.status_code))
   snap=response.json();filters=[f for f in snap['filters'] if f['name']=='NewsRS synthetic VST2']
   if len(filters)!=1:raise RuntimeError('VST filter not found')
   f=filters[0]
   result=client.post('/api/v1/obs/vst/toggle',json={**credentials,'source_uuid':snap['source_uuid'],
     'filter_name':f['name'],'expected_settings_sha256':f['settings_sha256'],'expected_index':f['index'],
     'expected_enabled':f['enabled'],'expected_stream_active':snap['stream_active'],
     'expected_recording_active':snap['recording_active'],'enabled':enabled,'confirmed':True})
   if result.status_code!=200 or result.json().get('outcome') not in ('changed','unchanged'):raise RuntimeError('VST product toggle failed: '+str(result.status_code)+' '+str(result.json().get('outcome')))
  await set_vst(False)
 started=False;recorded=None;state=None;active_initial=None;active_later=None
 try:
  if (await call('GetStreamStatus'))['outputActive'] is not False:raise RuntimeError('stream active')
  await call('StartRecord');started=True
  await asyncio.sleep(1)
  active_initial=(await call('GetRecordStatus'))['outputActive']
  active_initial_time=time.monotonic()
  audio_activation=time.monotonic()
  if os.environ.get('RUN_NEWSRS_AV_STREAM')=='1' or os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1':
   outcome=product_scene_control('audio_on')
   if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1':live_source_control={'on':outcome}
  else:
   await call('SetSceneItemEnabled',{'sceneName':scene_name,'sceneItemId':source['sceneItemId'],'sceneItemEnabled':True})
  if vst_test:
   await asyncio.sleep(2)
   await set_vst(True)
   await asyncio.sleep(3)
   await set_vst(False)
   await asyncio.sleep(3)
  elif os.environ.get('RUN_NEWSRS_AUDIO_REVOKE')=='1':
   await asyncio.sleep(1)
   revoked=client.post(f'/api/v1/tracks/{tone_job_ids[1]}/decisions',json={'decision':'rejected','expected_sequence':1})
   if revoked.status_code!=201:raise RuntimeError('synthetic revocation failed')
   if product_audio_name:
    try:
     with urllib.request.urlopen(product_segment_url,timeout=5):product_revoked_status=200
    except urllib.error.HTTPError as error:product_revoked_status=error.code
   await asyncio.sleep(8)
  elif os.environ.get('RUN_NEWSRS_AUDIO_LIVE_EDIT')=='1':
   import urllib.request
   expected_entries=client.get('/api/v1/playlist').json()['entries']
   if len(expected_entries)!=3:raise RuntimeError('synthetic live edit fixture mismatch')
   first_id,second_id,third_id=[item['id'] for item in expected_entries]
   for _ in range(80):
    with urllib.request.urlopen(base+'/live/status',timeout=5) as response:live_status=json.loads(response.read())
    if live_status.get('phase')=='sending' and live_status.get('entry_id')==first_id:break
    await asyncio.sleep(.1)
   else:raise RuntimeError('first synthetic tone did not start')
   playlist=client.get('/api/v1/playlist').json()
   changed=client.put('/api/v1/playlist/order',json={'entry_ids':[first_id,third_id,second_id],'expected_revision':playlist['revision']})
   if changed.status_code!=200:raise RuntimeError('synthetic reorder failed')
   removed=client.post(f'/api/v1/playlist/entries/{second_id}/remove',json={'expected_revision':changed.json()['revision']})
   if removed.status_code!=200:raise RuntimeError('synthetic removal failed')
   product_append_result={'reordered':True,'removed_upcoming':True}
   await asyncio.sleep(10)
   with urllib.request.urlopen(base+'/live/status',timeout=5) as response:live_status=json.loads(response.read())
   if live_status.get('phase')=='failed':raise RuntimeError('live stream failed after playlist edit')
  elif os.environ.get('RUN_NEWSRS_AUDIO_LIVE_SKIP')=='1':
   await asyncio.sleep(1)
   revoked=client.post(f'/api/v1/tracks/{tone_job_ids[1]}/decisions',json={'decision':'rejected','expected_sequence':1})
   if revoked.status_code!=201:raise RuntimeError('synthetic skip revocation failed')
   await asyncio.sleep(5)
   with urllib.request.urlopen(base+'/live/status',timeout=5) as response:live_status=json.loads(response.read())
   if live_status.get('phase')!='sending' or live_status.get('skipped')!=1:raise RuntimeError('live skip status mismatch')
   product_append_result={'skip_enabled':True,'status_during':live_status}
   await asyncio.sleep(4)
  elif os.environ.get('RUN_NEWSRS_AUDIO_LIVE_REPEAT')=='1':
   await asyncio.sleep(3 if title_test else 2)
   with urllib.request.urlopen(base+'/live/status',timeout=5) as response:live_status=json.loads(response.read())
   if live_status.get('phase')!='sending' or not live_status.get('entry_id'):raise RuntimeError('live status did not report a track')
   product_append_result={'repeat_enabled':True,'status_during':live_status}
   if title_test:
    with urllib.request.urlopen(f'http://127.0.0.1:{page_port}/api/v1/playback/lease/current',timeout=5) as response:current=json.loads(response.read()).get('reported')
    expected=client.get('/api/v1/playlist').json()['entries'][0]['title']
    if not current or current.get('title')!=expected:raise RuntimeError('visual bridge title mismatch')
    pixels=await visual_pixels()
    if baseline_pixels is None or pixels>=baseline_pixels-10:raise RuntimeError('OBS title overlay not rendered')
    title_result={'reported_title':current['title'],'baseline_red_pixels':baseline_pixels,'overlay_red_pixels':pixels}
   await asyncio.sleep(11 if title_test else 12)
  elif os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1':
   await asyncio.sleep(12)
   approved=client.post(f'/api/v1/tracks/{pending_append_track}/decisions',json={'decision':'approved','expected_sequence':0})
   if approved.status_code!=201 or approved.json().get('playlist_result')!='added':raise RuntimeError('synthetic live append failed')
   product_append_result={'approved_after_seconds':12,'playlist_result':'added'}
   await asyncio.sleep(9)
  elif os.environ.get('RUN_NEWSRS_AUDIO_APPEND')=='1':
   await asyncio.sleep(1)
   approved=client.post(f'/api/v1/tracks/{pending_append_track}/decisions',json={'decision':'approved','expected_sequence':0})
   if approved.status_code!=201 or approved.json().get('playlist_result')!='added':raise RuntimeError('synthetic automatic append failed')
   with urllib.request.urlopen(product_segment_url,timeout=10) as response:
    old_status=response.status;old_bytes=len(response.read())
   with urllib.request.urlopen(bridge_url,timeout=5) as response:
    updated=[line for line in response.read().decode('ascii').splitlines() if line.startswith('/hls/')]
   product_append_result={'old_segment_status':old_status,'old_segment_bytes':old_bytes,'updated_manifest_entries':len(updated)}
   await asyncio.sleep(8)
  else:await asyncio.sleep(9 if playlist_test else 4)
  state=(await call('GetMediaInputStatus',{'inputName':source_name})).get('mediaState')
  active_later=(await call('GetRecordStatus'))['outputActive']
  active_later_time=time.monotonic()
  if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1':live_source_control['off']=product_scene_control('audio_off')
  if title_test:
   for _ in range(30):
    with urllib.request.urlopen(f'http://127.0.0.1:{page_port}/api/v1/playback/lease/current',timeout=5) as response:current=json.loads(response.read()).get('reported')
    if current is None:break
    await asyncio.sleep(.2)
   else:raise RuntimeError('visual report did not clear')
   await asyncio.sleep(3)
   cleared=await visual_pixels()
   if cleared<baseline_pixels-5:raise RuntimeError('OBS title overlay did not clear')
   title_result['cleared_red_pixels']=cleared;title_result['report_cleared']=True
 finally:
  if started and (await call('GetRecordStatus'))['outputActive'] is True:recorded=await call('StopRecord')
 if not recorded:return {'audio_ok':False,'media_state':state,'recording_active_initial':active_initial,'recording_active_later':active_later,
                         'record_directory_ok':directory==str(output),'free_bytes':os.statvfs(output).f_bavail*os.statvfs(output).f_frsize,
                         'private_window_titles':private_window_titles()}
 for _ in range(30):
  if (await call('GetRecordStatus'))['outputActive'] is False:break
  await asyncio.sleep(.2)
 else:raise RuntimeError('recording did not stop')
 path=Path(recorded['outputPath']).resolve(strict=True)
 if path.parent!=output.resolve() or not path.is_file() or path.stat().st_size>100*1024*1024:raise RuntimeError('unexpected recording')
 decoded=Path('/work/home/synthetic-audio.pcm')
 ffmpeg=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-i',str(path),'-map','0:a:0','-ac','2' if vst_test else '1','-ar','48000','-f','s16le',str(decoded)],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,close_fds=True)
 if ffmpeg.returncode!=0:raise RuntimeError('recording audio decode failed')
 samples=decoded.read_bytes()
 if len(samples)%2:raise RuntimeError('invalid decoded samples')
 values=struct.unpack('<'+str(len(samples)//2)+'h',samples)
 rms=math.sqrt(sum(x*x for x in values)/max(1,len(values)))/32768
 if os.environ.get('RUN_NEWSRS_PIPELINE')=='1':
  comparison=compare_pipeline_audio(path)
  return {'decoded_seconds':round(len(values)/48000,2),'rms':round(rms,5),
          'recording_stopped':True,'audio_ok':comparison['matched'],'pipeline_audio_similarity':comparison}
 if vst_test:
  channels=(values[0::2],values[1::2])
  def window_info(channel,start,frequency):
   part=channel[start*48000:(start+1)*48000]
   if len(part)!=48000:return (0,0)
   rms=math.sqrt(sum(x*x for x in part)/len(part))/32768
   def mag(hz):
    real=imag=0.0
    for i,x in enumerate(part):
     phase=2*math.pi*hz*i/48000;real+=x*math.cos(phase);imag+=x*math.sin(phase)
    return math.hypot(real,imag)/len(part)
   return (rms,mag(frequency)/max(mag(660 if frequency==440 else 440),1e-9))
  before=[window_info(channel,2,freq) for channel,freq in zip(channels,(440,660))]
  wet=[window_info(channel,4,freq) for channel,freq in zip(channels,(440,660))]
  after=[window_info(channel,7,freq) for channel,freq in zip(channels,(440,660))]
  maps=Path(f'/proc/{config["obs_pid"]}/maps').read_text(errors='replace')
  mapped=all('/work/vst/'+name in maps for name in ('compressor-stereo.so','liblsp-plugins-vst2.so'))
  effect=all(first[0]>0.05 and last[0]>0.05 and abs(first[0]-last[0])<first[0]*.15
             and abs(first[0]-middle[0])>first[0]*.10 and min(first[1],middle[1],last[1])>3
             for first,middle,last in zip(before,wet,after))
  return {'decoded_seconds':round(len(values)/96000,2),'dry_before_rms':[round(v[0],5) for v in before],
          'wet_rms':[round(v[0],5) for v in wet],'dry_after_rms':[round(v[0],5) for v in after],
          'dominant_frequency_ratios':[[round(row[1],2) for row in phase] for phase in (before,wet,after)],
          'vst_libraries_mapped':mapped,'filter_path_verified':True,'managed_vst':os.environ.get('RUN_NEWSRS_VST_MANAGED')=='1',
          'media_state':state,'recording_stopped':True,'audio_ok':bool(mapped and effect)}
 # A synthetic 440 Hz sine should dominate nearby off-frequency energy.
 def magnitude(freq):
  real=imag=0.0
  for i,x in enumerate(values):
   phase=2*math.pi*freq*i/48000;real+=x*math.cos(phase);imag+=x*math.sin(phase)
  return math.hypot(real,imag)/max(1,len(values))
 if playlist_test:
  windows=[]
  for start in range(0,len(values)-48000+1,48000):
   chunk=values[start:start+48000];energies=[]
   for frequency in ((440,660,880) if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1' else (440,660)):
    real=imag=0.0
    for i,x in enumerate(chunk):
     phase=2*math.pi*frequency*i/48000;real+=x*math.cos(phase);imag+=x*math.sin(phase)
    energies.append(math.hypot(real,imag)/48000)
   windows.append([round(value,2) for value in energies])
  first=[i for i,row in enumerate(windows) if row[0]>500 and row[0]>3*max(row[1:])]
  second=[i for i,row in enumerate(windows) if row[1]>500 and row[1]>3*max(row[:1]+row[2:])]
  revoke=os.environ.get('RUN_NEWSRS_AUDIO_REVOKE')=='1'
  correct=bool(first and not second) if revoke else bool(first and second and min(first)<min(second))
  if os.environ.get('RUN_NEWSRS_AUDIO_LIVE_EDIT')=='1':
   third=[i for i,row in enumerate(windows) if row[2]>500 and row[2]>3*max(row[:2])]
   correct=bool(first and not second and third and min(first)<min(third))
  elif os.environ.get('RUN_NEWSRS_AUDIO_LIVE_SKIP')=='1':
   third=[i for i,row in enumerate(windows) if row[2]>500 and row[2]>3*max(row[:2])]
   correct=bool(first and not second and third and min(first)<min(third))
  elif os.environ.get('RUN_NEWSRS_AUDIO_LIVE_REPEAT')=='1':
   correct=bool(correct and any(i>min(second) for i in first))
  elif os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1' and not revoke:
   third=[i for i,row in enumerate(windows) if row[2]>500 and row[2]>3*max(row[:2])]
   silent=[i for i,row in enumerate(windows) if max(row)<50]
   correct=bool(correct and third and min(second)<min(third) and any(max(second)<i<min(third) for i in silent))
  return {'decoded_seconds':round(len(values)/48000,2),'rms':round(rms,5),'frequency_windows':windows,'media_state':state,
          'recording_stopped':True,'revocation_test':revoke or os.environ.get('RUN_NEWSRS_AUDIO_LIVE_SKIP')=='1','live_title':title_result,'audio_ok':correct}
 target=magnitude(440);side=max(magnitude(380),magnitude(500),1e-9)
 return {'decoded_seconds':round(len(values)/48000,2),'rms':round(rms,5),'tone_to_side_ratio':round(target/side,2),
         'media_state':state,'recording_stopped':True,'audio_ok':len(values)>48000 and rms>0.02 and target/side>3,
         'recording_active_initial':active_initial,'recording_active_later':active_later,
         'recording_active_initial_monotonic':active_initial_time,'recording_active_later_monotonic':active_later_time}

async def configure_synthetic_stream(port,password,receiver_port,key='newsrs-synthetic',base_height=360):
 if os.environ.get('RUN_NEWSRS_STREAM_CONTROL')!='1' or not 1024<=receiver_port<=65535 or key not in ('newsrs-synthetic','newsrs-synthetic-changed'):raise RuntimeError('stream isolation required')
 if base_height not in (360,480):raise RuntimeError('invalid synthetic canvas')
 async with connect(f'ws://127.0.0.1:{port}',proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
  hello=await _receive(ws);auth=_dictionary(_dictionary(hello.get('d')).get('authentication'))
  token=_token(password,auth['salt'],auth['challenge'])
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':token,'eventSubscriptions':0}})
  if (await _receive(ws)).get('op')!=2:raise RuntimeError('identify')
  async def call(kind,data=None):
   if kind not in ('GetStreamStatus','SetVideoSettings','SetProfileParameter','SetStreamServiceSettings','GetStreamServiceSettings'):raise RuntimeError('request not allowed')
   request={'requestType':kind,'requestId':kind}
   if data is not None:request['requestData']=data
   await _send(ws,{'op':6,'d':request});reply=await _receive(ws);body=_dictionary(reply.get('d'))
   if reply.get('op')!=7 or body.get('requestId')!=kind or _dictionary(body.get('requestStatus')).get('result') is not True:raise RuntimeError('stream setup rejected: '+kind)
   return _dictionary(body.get('responseData',{}))
  if (await call('GetStreamStatus'))['outputActive'] is not False:raise RuntimeError('unexpected active stream')
  await call('SetVideoSettings',{'baseWidth':640,'baseHeight':base_height,'outputWidth':640,'outputHeight':360,'fpsNumerator':15,'fpsDenominator':1})
  for category,name,value in [('Output','Mode','Simple'),('SimpleOutput','StreamEncoder','x264'),('SimpleOutput','VBitrate','400'),('SimpleOutput','ABitrate','96')]:
   await call('SetProfileParameter',{'parameterCategory':category,'parameterName':name,'parameterValue':value})
  server=f'rtmp://127.0.0.1:{receiver_port}/live'
  await call('SetStreamServiceSettings',{'streamServiceType':'rtmp_custom','streamServiceSettings':{'server':server,'key':key}})
  service=await call('GetStreamServiceSettings'); settings=_dictionary(service.get('streamServiceSettings'))
  if service.get('streamServiceType')!='rtmp_custom' or settings.get('server')!=server or settings.get('key')!=key:raise RuntimeError('synthetic stream settings mismatch')

async def synthetic_transform(port,password,scene_name,source_name):
 if os.environ.get('RUN_NEWSRS_AV_STREAM')!='1' or not scene_name.startswith('NewsRS scéna ') or not source_name.startswith('NewsRS obraz '):
  raise RuntimeError('Unexpected synthetic transform target')
 async with connect(f'ws://127.0.0.1:{port}',proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
  hello=await _receive(ws);auth=_dictionary(_dictionary(hello.get('d')).get('authentication'))
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(password,auth['salt'],auth['challenge']),'eventSubscriptions':0}})
  if (await _receive(ws)).get('op')!=2:raise RuntimeError('identify')
  async def call(kind,data):
   await _send(ws,{'op':6,'d':{'requestType':kind,'requestId':kind,'requestData':data}})
   reply=await _receive(ws);body=_dictionary(reply.get('d'))
   if reply.get('op')!=7 or body.get('requestId')!=kind or not _dictionary(body.get('requestStatus')).get('result'):raise RuntimeError('transform read rejected')
   return _dictionary(body.get('responseData'))
  item=await call('GetSceneItemId',{'sceneName':scene_name,'sourceName':source_name})
  return (await call('GetSceneItemTransform',{'sceneName':scene_name,'sceneItemId':item['sceneItemId']}))['sceneItemTransform']

async def set_synthetic_item(port,password,scene_name,source_name,enabled):
 if os.environ.get('RUN_NEWSRS_AV_STREAM')!='1' or not scene_name.startswith('NewsRS scéna ') or source_name!='NewsRS synthetic color control' or enabled is not False:
  raise RuntimeError('synthetic scene required')
 async with connect(f'ws://127.0.0.1:{port}',proxy=None,compression=None,max_size=1048576,open_timeout=3,close_timeout=1,ping_interval=None) as ws:
  hello=await _receive(ws);auth=_dictionary(_dictionary(hello.get('d')).get('authentication'))
  token=_token(password,auth['salt'],auth['challenge'])
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':token,'eventSubscriptions':0}})
  if (await _receive(ws)).get('op')!=2:raise RuntimeError('identify')
  async def call(kind,data):
   if kind not in ('GetSceneItemId','SetSceneItemEnabled'):raise RuntimeError('request not allowed')
   await _send(ws,{'op':6,'d':{'requestType':kind,'requestId':kind,'requestData':data}})
   reply=await _receive(ws);body=_dictionary(reply.get('d'))
   if reply.get('op')!=7 or body.get('requestId')!=kind or _dictionary(body.get('requestStatus')).get('result') is not True:raise RuntimeError('synthetic scene item rejected')
   return _dictionary(body.get('responseData',{}))
  item=await call('GetSceneItemId',{'sceneName':scene_name,'sourceName':source_name})
  await call('SetSceneItemEnabled',{'sceneName':scene_name,'sceneItemId':item['sceneItemId'],'sceneItemEnabled':enabled})

def inspect_synthetic_capture(path):
 video=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-ss','3','-i',str(path),'-map','0:v:0','-frames:v','1',
                       '-vf','scale=64:36','-pix_fmt','rgb24','-f','rawvideo','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,close_fds=True)
 if video.returncode!=0 or len(video.stdout)!=64*36*3:raise RuntimeError('capture video decode failed')
 red=sum(1 for i in range(0,len(video.stdout),3) if video.stdout[i]>180 and video.stdout[i+1]<90 and video.stdout[i+2]<90)
 audio=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-i',str(path),'-map','0:a:0','-ac','1','-ar','48000',
                       '-f','s16le','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,close_fds=True)
 if audio.returncode!=0 or len(audio.stdout)%2 or len(audio.stdout)>4*1024*1024:raise RuntimeError('capture audio decode failed')
 values=struct.unpack('<'+str(len(audio.stdout)//2)+'h',audio.stdout); windows=[]
 if os.environ.get('RUN_NEWSRS_PIPELINE')=='1':
  comparison=compare_pipeline_audio(path)
  return {'red_pixels':red,'audio_seconds':round(len(values)/48000,2),
          'audio_order_ok':comparison['matched'],'video_ok':red>2000,'pipeline_audio_similarity':comparison}
 for start in range(0,len(values)-48000+1,48000):
  chunk=values[start:start+48000];energies=[]
  for frequency in (440,660):
   real=imag=0.0
   for i,x in enumerate(chunk):
    phase=2*math.pi*frequency*i/48000;real+=x*math.cos(phase);imag+=x*math.sin(phase)
   energies.append(math.hypot(real,imag)/48000)
  windows.append([round(value,2) for value in energies])
 first=[i for i,(a,b) in enumerate(windows) if a>300 and a>3*b]
 second=[i for i,(a,b) in enumerate(windows) if b>300 and b>3*a]
 return {'red_pixels':red,'audio_seconds':round(len(values)/48000,2),'frequency_windows':windows,
         'audio_order_ok':bool(first and second and min(first)<min(second)),'video_ok':red>2000}

def compare_pipeline_audio(path):
 from audio_similarity import similarity
 def decode(source):
  result=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-i',str(source),'-map','0:a:0',
                         '-ac','1','-ar','8000','-f','s16le','pipe:1'],stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE,timeout=20,close_fds=True)
  if result.returncode!=0 or len(result.stdout)>1024*1024:raise RuntimeError('audio comparison decode failed')
  return result.stdout
 return similarity(decode(root/'music-artifacts'/f'{pipeline_meta["job_id"]}.wav'),decode(path))

def private_window_titles():
 import ctypes
 x=ctypes.CDLL('libX11.so.6');x.XOpenDisplay.argtypes=[ctypes.c_char_p];x.XOpenDisplay.restype=ctypes.c_void_p
 x.XDefaultRootWindow.argtypes=[ctypes.c_void_p];x.XDefaultRootWindow.restype=ctypes.c_ulong
 x.XQueryTree.argtypes=[ctypes.c_void_p,ctypes.c_ulong,ctypes.POINTER(ctypes.c_ulong),ctypes.POINTER(ctypes.c_ulong),ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),ctypes.POINTER(ctypes.c_uint)]
 x.XFetchName.argtypes=[ctypes.c_void_p,ctypes.c_ulong,ctypes.POINTER(ctypes.c_void_p)];x.XFree.argtypes=[ctypes.c_void_p];x.XCloseDisplay.argtypes=[ctypes.c_void_p]
 display=x.XOpenDisplay(None)
 if not display:return []
 names=[]
 def visit(window,depth):
  title=ctypes.c_void_p()
  if x.XFetchName(display,window,ctypes.byref(title)) and title.value:
   names.append(ctypes.string_at(title).decode('utf-8','replace')[:120]);x.XFree(title)
  if depth>4:return
  root=ctypes.c_ulong();parent=ctypes.c_ulong();children=ctypes.POINTER(ctypes.c_ulong)();count=ctypes.c_uint()
  if x.XQueryTree(display,window,ctypes.byref(root),ctypes.byref(parent),ctypes.byref(children),ctypes.byref(count)):
   try:
    for i in range(count.value):visit(children[i],depth+1)
   finally:
    if children:x.XFree(children)
 try:visit(x.XDefaultRootWindow(display),0)
 finally:x.XCloseDisplay(display)
 return [name for name in names if name][:30]

def png_chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
synthetic=b'\x89PNG\r\n\x1a\n'+png_chunk(b'IHDR',struct.pack('>IIBBBBB',64,36,8,6,0,0,0))+png_chunk(b'IDAT',zlib.compress((b'\x00'+bytes([240,32,32,255])*64)*36))+png_chunk(b'IEND',b'')
decoder_self_test=red_pixels(synthetic)
if not decoder_self_test or decoder_self_test['red_pixels']!=2304:raise RuntimeError('PNG control failed')
config=json.loads(sys.stdin.readline())
root=Path('/work/home/newsrs-synthetic');root.mkdir(mode=0o700)
monkeypatch=MonkeyPatch()
agent=None;bridge=None;audio_bridge=None;receiver=None;playlist_server=None;product_server=None;playlist_requests=[];playlist_denials=[];tone_job_ids=[];audio_activation=None;product_revoked_status=None;product_segment_url=None;pending_append_track=None;product_append_result=None;live_source_control=None;managed_started=False;managed_stopped=None;managed_visual_started=False;managed_visual_stopped=None
visual_token=secrets.token_urlsafe(32);audio_token=secrets.token_urlsafe(32);playlist_token=secrets.token_urlsafe(32);playback_token=secrets.token_urlsafe(32)
def ready_line(process):
 ready,_,_=select.select([process.stdout],[],[],10)
 if not ready:raise RuntimeError('service timeout')
 line=process.stdout.readline().strip()
 if not line or any(token in line for token in (visual_token,audio_token,playlist_token,playback_token)):raise RuntimeError('service failed')
 return line
def product_scene_control(action):
 credentials={'port':config['port'],'password':config['password'],'scene_name':visual_value['scene_name'],'action':action,
              'audio_name':visual_value['audio_name'],'audio_port':int(base.rsplit(':',1)[1]),'audio_kind':'live' if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1' else 'hls'}
 preview=client.post('/api/v1/obs/scene-control/preview',json=credentials)
 if preview.status_code!=200 or not preview.json().get('ticket'):raise RuntimeError('scene control preview failed: '+str(preview.status_code)+' '+str(preview.json().get('outcome')))
 if os.environ.get('RUN_NEWSRS_AV_STREAM')=='1' and preview.json().get('visual')!={'state':'match','width':640,'height':360,'base_width':640,'base_height':360}:
  raise RuntimeError('scene canvas dimensions not confirmed')
 response=client.post('/api/v1/obs/scene-control/execute',json={**credentials,'ticket':preview.json()['ticket'],'confirmed':True})
 if response.status_code!=200 or response.json().get('outcome') not in ('changed','unchanged'):
  raise RuntimeError('scene control failed: '+str(response.status_code)+' '+str(response.json().get('outcome')))
 return response.json()['outcome']
try:
 if os.environ.get('RUN_NEWSRS_PIPELINE')=='1':
  from fastapi.testclient import TestClient
  from newsrs.main import app
  from newsrs.tracks import _canonical
  pipeline_meta=json.loads(Path('/work/pipeline/meta.json').read_text())
  if set(pipeline_meta)!={'job_id','entry_id','audio_sha256'} or not all(_canonical(pipeline_meta[k]) for k in ('job_id','entry_id')):
   raise RuntimeError('invalid pipeline metadata')
  shutil.copyfile('/work/pipeline/newsrs.sqlite3',root/'newsrs.sqlite3')
  (root/'music-artifacts').mkdir(mode=0o700)
  audio_file=root/'music-artifacts'/f'{pipeline_meta["job_id"]}.wav'
  shutil.copyfile('/work/pipeline/audio.wav',audio_file);audio_file.chmod(0o600)
  if hashlib.sha256(audio_file.read_bytes()).hexdigest()!=pipeline_meta['audio_sha256']:raise RuntimeError('pipeline audio hash mismatch')
  monkeypatch.setenv('NEWSRS_DATA_DIR',str(root))
  client=TestClient(app,client=('127.0.0.1',12345))
  playlist=client.get('/api/v1/playlist').json()
  if len(playlist['entries'])!=1:raise RuntimeError('pipeline playlist must contain one track')
  entry=playlist['entries'][0]
  if (entry['id']!=pipeline_meta['entry_id'] or entry['artifact_id']!=pipeline_meta['job_id']
      or not all(entry[k] for k in ('approved','source_current','lyric_current','file_present'))):
   raise RuntimeError('pipeline playlist mismatch')
  scene_response=client.post('/api/v1/visual/scenes',json={'name':'Test'})
  if scene_response.status_code!=201:raise RuntimeError('pipeline scene creation failed')
  scene=scene_response.json()['id']
 else:
  client, scene, playlist=fixture_playlist_scene(root,monkeypatch)
 image=client.post('/api/v1/visual/assets',content=synthetic,headers={'Content-Type':'application/octet-stream','X-NewsRS-Title':'Synthetic'}).json()
 updated=client.put(f'/api/v1/visual/scenes/{scene}',json={'name':'Syntetická scéna','expected_revision':1,
    'items':[{'asset_id':image['id'],'fit':'cover','duration_seconds':60}]} )
 if updated.status_code!=200:raise RuntimeError('synthetic scene setup failed')
 audio_url=None;audio_bridge_matches=None
 if os.environ.get('RUN_NEWSRS_AUDIO')=='1':
  from sqlalchemy.orm import Session
  from newsrs.db import create_sqlite_engine
  from newsrs.models import GenerationJob
  from newsrs.job_queue import JobQueue, JobSpec
  engine=create_sqlite_engine(root/'newsrs.sqlite3')
  with Session(engine) as session: lyric_id=session.get(GenerationJob,playlist['entries'][0]['artifact_id']).lyric_revision_id
  queue=JobQueue(engine);tones=[];revision=playlist['revision']
  playlist_test=os.environ.get('RUN_NEWSRS_AUDIO_PLAYLIST')=='1'
  product_test=os.environ.get('RUN_NEWSRS_AUDIO_PRODUCT')=='1'
  pipeline_test=os.environ.get('RUN_NEWSRS_PIPELINE')=='1'
  if pipeline_test:
   tones=[(entry['id'],bytes.fromhex(pipeline_meta['audio_sha256']))]
   tone_job_ids.append(pipeline_meta['job_id'])
  if product_test and not pipeline_test:
   for entry in playlist['entries']:
    removed=client.post(f'/api/v1/playlist/entries/{entry["id"]}/remove',json={'expected_revision':revision})
    if removed.status_code!=200:raise RuntimeError('synthetic playlist cleanup failed')
    revision=removed.json()['revision']
  append_test=os.environ.get('RUN_NEWSRS_AUDIO_APPEND')=='1' or os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1'
  for frequency in (() if pipeline_test else (440,660,880) if append_test else (440,660) if playlist_test else (440,)):
   seconds=4 if playlist_test else 10
   job,_=queue.enqueue('synthetic-tone-'+str(frequency),JobSpec(lyric_id,'yue2','model',10,42));lease=queue.claim()
   tone=root/'music-artifacts'/f'{job.id}.wav'
   amplitude=24576 if os.environ.get('RUN_NEWSRS_VST')=='1' else 8192
   right_frequency=660 if os.environ.get('RUN_NEWSRS_VST')=='1' else frequency
   one_second=b''.join(struct.pack('<hh',int(amplitude*math.sin(2*math.pi*frequency*i/48000)),int(amplitude*math.sin(2*math.pi*right_frequency*i/48000))) for i in range(48000))
   with wave.open(str(tone),'wb') as out:
    out.setnchannels(2);out.setsampwidth(2);out.setframerate(48000);out.writeframes(one_second*seconds)
   tone.chmod(0o600);raw=tone.read_bytes()
   queue.finish_artifact(job.id,lease.token,hashlib.sha256(raw).hexdigest(),{'bytes':len(raw),'frames':48000*seconds,'sample_rate':48000,'channels':2,'sample_width':2})
   if append_test and frequency==880 and os.environ.get('RUN_NEWSRS_AUDIO_LIVE_SKIP')!='1' and os.environ.get('RUN_NEWSRS_AUDIO_LIVE_EDIT')!='1':
    pending_append_track=job.id;continue
   if client.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'approved','expected_sequence':0}).status_code!=201:raise RuntimeError('tone approval failed')
   added=client.post('/api/v1/playlist/entries',json={'artifact_id':job.id,'expected_revision':revision})
   if added.status_code!=201:raise RuntimeError('tone playlist failed')
   revision=added.json()['revision'];tones.append((added.json()['entries'][-1]['id'],hashlib.sha256(raw).digest()));tone_job_ids.append(job.id)
  if append_test:
   rules=client.put('/api/v1/playlist/rules',json={'repeat':os.environ.get('RUN_NEWSRS_AUDIO_LIVE_REPEAT')=='1','skip_invalid':os.environ.get('RUN_NEWSRS_AUDIO_LIVE_SKIP')=='1','auto_add_approved':True,'expected_revision':0})
   if rules.status_code!=200:raise RuntimeError('synthetic auto append setup failed')
 agent_env=dict(os.environ);agent_env['NEWSRS_AGENT_VISUAL_TOKEN']=visual_token;agent_env['NEWSRS_AGENT_VISUAL_SCENE_ID']=scene
 if os.environ.get('RUN_NEWSRS_AUDIO')=='1':agent_env['NEWSRS_AGENT_AUDIO_TOKEN']=audio_token
 if os.environ.get('RUN_NEWSRS_AUDIO_PRODUCT')=='1':agent_env['NEWSRS_AGENT_PLAYLIST_TOKEN']=playlist_token
 if os.environ.get('RUN_NEWSRS_AUDIO_LIVE_TITLE')=='1':
  agent_env['NEWSRS_AGENT_PLAYBACK_TOKEN']=playback_token;agent_env['NEWSRS_AGENT_VISUAL_NOW_PLAYING']='1'
 agent_code="import sys,runpy;sys.path[:0]=['/work/backend','/work/packages'];sys.argv=['newsrs.agent_audio_api','--unix'];runpy.run_module('newsrs.agent_audio_api',run_name='__main__')"
 agent=subprocess.Popen(['/usr/bin/python3','-I','-S','-c',agent_code],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=agent_env,close_fds=True)
 socket_path=ready_line(agent)
 if os.environ.get('RUN_NEWSRS_VISUAL_MANAGED')=='1':
  monkeypatch.setenv('PYTHONPATH','/work/backend:/work/packages')
  monkeypatch.setattr('newsrs.obs_visual_runtime.visual_assets_dir',lambda: Path('/work/visual'))
  result=client.post('/api/v1/obs/visual-bridge/start',json={'scene_id':scene,'allow_local_clients':True,'allow_current':True})
  if result.status_code!=200 or result.json().get('status')!='running':raise RuntimeError('managed visual bridge failed to start')
  managed_visual_started=True;page_port=result.json()['port']
 else:
  bridge_command=['/usr/bin/python3','-I','-S','/work/backend/newsrs/sandbox_visual_bridge.py','--socket',socket_path,
                           '--dist','/work/visual','--scene-id',scene,'--allow-local-clients']
  if os.environ.get('RUN_NEWSRS_AUDIO_LIVE_TITLE')=='1':bridge_command.append('--allow-current')
  bridge=subprocess.Popen(bridge_command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,close_fds=True)
  bridge.stdin.write(visual_token+'\n');bridge.stdin.flush();bridge.stdin.close()
  bridge_info=json.loads(ready_line(bridge));page_port=int(bridge_info['url'].split(':')[2].split('/')[0])
 if os.environ.get('RUN_NEWSRS_AUDIO')=='1':
  if os.environ.get('RUN_NEWSRS_AUDIO_MANAGED')=='1':
   monkeypatch.setenv('PYTHONPATH','/work/backend:/work/packages')
   started=client.post('/api/v1/obs/hls-bridge/start',json={'allow_local_clients':True,'ffmpeg_path':'/usr/bin/ffmpeg'})
   if started.status_code!=200 or started.json().get('status')!='running':raise RuntimeError('managed bridge failed to start')
   managed_started=True;base=f'http://127.0.0.1:{started.json()["port"]}';bridge_url=base+'/hls/index.m3u8'
  else:
   bridge_script='sandbox_hls_bridge.py' if product_test else 'sandbox_audio_bridge.py'
   command=['/usr/bin/python3','-I','-S','/work/backend/newsrs/'+bridge_script,'--socket',socket_path,'--allow-local-clients']
   if product_test:command.append('--trace')
   if os.environ.get('RUN_NEWSRS_AUDIO_LIVE_TITLE')=='1':command.append('--coordinate-playback')
   audio_bridge=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,close_fds=True)
   audio_bridge.stdin.write(audio_token+'\n'+(playlist_token+'\n' if product_test else '')+(playback_token+'\n' if os.environ.get('RUN_NEWSRS_AUDIO_LIVE_TITLE')=='1' else ''));audio_bridge.stdin.flush();audio_bridge.stdin.close()
   bridge_url=json.loads(ready_line(audio_bridge))['url'];base=bridge_url.partition('/hls/')[0] if product_test else bridge_url
  tone_urls=[base+f'/api/v1/playlist/entries/{entry}/audio' for entry,_ in tones]
  checks=[];tone_data=[]
  for tone_url,(_,digest) in zip(tone_urls,tones):
   with urllib.request.urlopen(tone_url,timeout=5) as response:
    segment=response.read();tone_data.append(segment);checks.append(hashlib.sha256(segment).digest()==digest)
  audio_bridge_matches=all(checks);audio_url=tone_urls[0]
  if not audio_bridge_matches:raise RuntimeError('audio bridge mismatch')
  if playlist_test and not product_test:
   from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
   import threading
   ts_test=os.environ.get('RUN_NEWSRS_AUDIO_HLS_TS')=='1';extension='ts' if ts_test else 'wav';segments=[]
   if ts_test:
    for index,segment in enumerate(tone_data):
     encoded=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-f','wav','-i','pipe:0','-c:a','aac','-b:a','160k',
                             '-muxdelay','0','-output_ts_offset',str(index*4),'-f','mpegts','pipe:1'],input=segment,
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,close_fds=True)
     if encoded.returncode or not 0<len(encoded.stdout)<2*1024*1024:raise RuntimeError('synthetic segment encode failed')
     segments.append(encoded.stdout)
   class SyntheticPlaylistHandler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
     playlist_requests.append((self.path,time.monotonic()))
     if self.path=='/test.m3u8':
      content=(f'#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:4\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:4.0,\n/0.{extension}\n#EXTINF:4.0,\n/1.{extension}\n#EXT-X-ENDLIST\n').encode()
      self.send_response(200);self.send_header('Content-Type','application/vnd.apple.mpegurl');self.send_header('Content-Length',str(len(content)));self.end_headers();self.wfile.write(content)
     elif ts_test and self.path in ('/0.ts','/1.ts'):
      index=int(self.path[1])
      try:
       with urllib.request.urlopen(tone_urls[index],timeout=5) as source:current=source.read()
       if hashlib.sha256(current).digest()!=tones[index][1]:raise OSError('changed')
       content=segments[index]
       self.send_response(200);self.send_header('Content-Type','video/mp2t');self.send_header('Content-Length',str(len(content)));self.end_headers();self.wfile.write(content)
      except urllib.error.HTTPError as error:
       playlist_denials.append([self.path,error.code]);self.send_error(error.code if error.code in (404,409) else 502)
      except OSError:
       playlist_denials.append([self.path,502]);self.send_error(502)
     elif self.path in ('/0.wav','/1.wav'):
      req=urllib.request.Request(tone_urls[int(self.path[1])],headers={'Range':self.headers['Range']} if 'Range' in self.headers else {})
      try:
       with urllib.request.urlopen(req,timeout=5) as source:
        content=source.read();self.send_response(source.status)
        self.send_header('Content-Type','audio/wav');self.send_header('Content-Length',str(len(content)))
        if source.getheader('Content-Range'):self.send_header('Content-Range',source.getheader('Content-Range'))
        self.end_headers();self.wfile.write(content)
      except OSError:pass
     else:self.send_error(404)
   playlist_server=ThreadingHTTPServer(('127.0.0.1',0),SyntheticPlaylistHandler)
   threading.Thread(target=playlist_server.serve_forever,daemon=True).start()
   audio_url=f'http://127.0.0.1:{playlist_server.server_port}/test.m3u8'
  elif product_test:
   with urllib.request.urlopen(bridge_url,timeout=5) as response:manifest=response.read().decode('ascii').splitlines()
   segment_paths=[line for line in manifest if line.startswith('/hls/')]
   if len(segment_paths)!=(1 if pipeline_test else 3 if (os.environ.get('RUN_NEWSRS_AUDIO_LIVE_SKIP')=='1' or os.environ.get('RUN_NEWSRS_AUDIO_LIVE_EDIT')=='1') else 2):raise RuntimeError('unexpected synthetic manifest')
   product_segment_url=base+segment_paths[-1]
   audio_url=base+'/live/audio.ts' if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1' else bridge_url
 asset_url=f'http://127.0.0.1:{page_port}/api/v1/visual/assets/{image["id"]}/content?cycle=0'
 for attempt in range(30):
  try:
   with urllib.request.urlopen(asset_url,timeout=2) as response:bridge_image=response.read()
   break
  except OSError:
   if attempt==29:raise
   time.sleep(.1)
 bridge_image_matches=hashlib.sha256(bridge_image).digest()==hashlib.sha256(synthetic).digest()
 if os.environ.get('RUN_NEWSRS_AV_STREAM')=='1':
  # Create the source for the final canvas size; later stream setup uses a
  # different, still loopback-only port and never connects to this placeholder.
  asyncio.run(configure_synthetic_stream(config['port'],config['password'],19354,base_height=480))
  mismatch_body=payload(scene,config['port']);mismatch_body.update({'password':config['password'],'page_port':page_port,'show_current':False})
  mismatch_body.update({'include_playlist_audio':True,'audio_kind':'hls','audio_port':int(base.rsplit(':',1)[1])})
  mismatch_scene=client.post('/api/v1/obs/create-visual-scene',json=mismatch_body)
  if mismatch_scene.status_code!=200 or mismatch_scene.json().get('outcome')!='created':raise RuntimeError('synthetic mismatch scene creation failed')
  asyncio.run(configure_synthetic_stream(config['port'],config['password'],19354))
  mismatch=client.post('/api/v1/obs/scene-control/preview',json={'port':config['port'],'password':config['password'],
      'scene_name':mismatch_scene.json()['scene_name'],'action':'scene','audio_name':mismatch_scene.json()['audio_name'],
      'audio_port':int(base.rsplit(':',1)[1]),'audio_kind':'hls'})
  if mismatch.status_code!=200 or mismatch.json().get('visual')!={'state':'mismatch','width':640,'height':480,'base_width':640,'base_height':360}:
   raise RuntimeError('actual OBS canvas mismatch not detected: '+str(mismatch.status_code)+' '+str(mismatch.json())[:500])
  resize_body={'port':config['port'],'password':config['password'],'scene_name':mismatch_scene.json()['scene_name'],
      'action':'resize_visual','audio_name':mismatch_scene.json()['audio_name'],
      'audio_port':int(base.rsplit(':',1)[1]),'audio_kind':'hls'}
  resize_preview=client.post('/api/v1/obs/scene-control/preview',json=resize_body)
  if resize_preview.status_code!=200 or resize_preview.json().get('visual',{}).get('state')!='mismatch':raise RuntimeError('resize preview failed')
  resize_result=client.post('/api/v1/obs/scene-control/execute',json={**resize_body,'ticket':resize_preview.json()['ticket'],'confirmed':True})
  if resize_result.status_code!=200 or resize_result.json().get('outcome')!='changed':raise RuntimeError('actual OBS resize failed: '+str(resize_result.json().get('outcome')))
  resize_check=client.post('/api/v1/obs/scene-control/preview',json=resize_body)
  if resize_check.status_code!=200 or resize_check.json().get('visual')!={'state':'match','width':640,'height':360,'base_width':640,'base_height':360}:raise RuntimeError('actual OBS resized source not verified')
  resized_transform=asyncio.run(synthetic_transform(config['port'],config['password'],mismatch_scene.json()['scene_name'],mismatch_scene.json()['input_name']))
  fit_body={**resize_body,'action':'fit_visual'}
  for _ in range(10):
   fit_preview=client.post('/api/v1/obs/scene-control/preview',json=fit_body)
   if fit_preview.status_code!=200 or not fit_preview.json().get('ticket'):raise RuntimeError('fit preview failed: '+str(fit_preview.json().get('outcome')))
   fit_result=client.post('/api/v1/obs/scene-control/execute',json={**fit_body,'ticket':fit_preview.json()['ticket'],'confirmed':True})
   if fit_result.status_code==200 and fit_result.json().get('outcome')=='conflict':
    time.sleep(.5);continue # No command was sent; obtain a fresh preview.
   break
  if fit_result.status_code!=200 or fit_result.json().get('outcome') not in ('changed','unchanged'):raise RuntimeError('actual OBS fit failed: '+str(fit_result.json().get('outcome')))
 body=payload(scene,config['port']);body['password']=config['password'];body['page_port']=page_port;body['show_current']=False
 audio=client.post('/api/v1/obs/create-visual-scene',json={**body,'include_playlist_audio':True,'audio_port':19321})
 audio_value=audio.json()
 body=payload(scene,config['port']);body['password']=config['password'];body['page_port']=page_port;body['show_current']=os.environ.get('RUN_NEWSRS_AUDIO_LIVE_TITLE')=='1'
 if os.environ.get('RUN_NEWSRS_AUDIO_PRODUCT')=='1':body.update({'include_playlist_audio':True,'audio_kind':'live' if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1' else 'hls','audio_port':int(base.rsplit(':',1)[1])})
 visual=client.post('/api/v1/obs/create-visual-scene',json=body);visual_value=visual.json()
 if os.environ.get('RUN_NEWSRS_AV_STREAM')=='1':
  # Exercise the scene whose existing browser input was resized above, not
  # only a fresh scene created after changing the canvas dimensions.
  visual_value=mismatch_scene.json()
 snapshot=client.post('/api/v1/obs/check',json={'port':config['port'],'password':config['password']})
 status_data=snapshot.json() if snapshot.status_code==200 else {}
 if os.environ.get('RUN_NEWSRS_AV_STREAM')=='1':
  if visual.status_code!=200 or visual_value.get('outcome')!='created':raise RuntimeError('synthetic scene creation failed')
  scene_control_result=product_scene_control('scene')
 observed={}
 if visual.status_code==200 and visual_value.get('outcome')=='created':
  try:observed=asyncio.run(asyncio.wait_for(observe(config['port'],config['password'],visual_value['scene_name'],visual_value['input_name'],audio_url,visual_value.get('audio_name') if os.environ.get('RUN_NEWSRS_AUDIO_PRODUCT')=='1' else None),timeout=45 if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1' else 35))
  except Exception as error:observed={'observation_error':type(error).__name__,'observation_message':str(error)[:150]}
 text_observation=None
 if os.environ.get('RUN_NEWSRS_TEXT_LAYERS')=='1':
  if not observed.get('browser_showing'):raise RuntimeError('synthetic browser source is not showing')
  text_observation=asyncio.run(asyncio.wait_for(observe_text_layers(config['port'],config['password'],visual_value['input_name'],client,scene,image),timeout=55))
 video=observed.get('video_before') or {}
 status_check_ok=(snapshot.status_code==200 and status_data.get('active') is False
                  and all(status_data.get(a)==video.get(b) and status_data.get(a) is not None
                          for a,b in [('width','outputWidth'),('height','outputHeight'),('fps_numerator','fpsNumerator'),('fps_denominator','fpsDenominator')]))
 product_video=None
 if os.environ.get('RUN_NEWSRS_VIDEO_APPLY')=='1':
  credentials={'port':config['port'],'password':config['password']}
  preview=client.post('/api/v1/obs/video/preview',json=credentials)
  first=preview.json() if preview.status_code==200 else {}
  desired={'width':640,'height':360,'fps_numerator':15,'fps_denominator':1}
  if first.get('outcome')!='preview' or first.get('stream_active') or first.get('recording_active'):raise RuntimeError('video preview failed')
  def write_video(previous,target):
   response=client.post('/api/v1/obs/video/apply',json={**credentials,'expected':previous['video'],
       'expected_profile':previous['profile'],'target':target,'confirmed':True})
   if response.status_code!=200:raise RuntimeError('video apply failed')
   return response.json()
  changed=write_video(first,desired)
  if changed.get('outcome') not in ('applied','unchanged'):raise RuntimeError('video not applied: '+str(changed.get('outcome')))
  old=first['video'];original={key:old[key] for key in ('width','height','fps_numerator','fps_denominator')}
  restored=write_video(changed,original)
  product_video={'changed':changed.get('outcome'),'restored':restored.get('outcome'),
                 'before':first['video'],'after':changed.get('video'),'restored_video':restored.get('video')}
  if restored.get('outcome') not in ('applied','unchanged') or restored.get('video')!=old:raise RuntimeError('video restore failed')
 if os.environ.get('RUN_NEWSRS_AGENT_VIDEO_APPLY')=='1':
  from fastapi.testclient import TestClient
  from newsrs.agent_audio_api import app as agent_app
  preview_token=secrets.token_urlsafe(32);write_token=secrets.token_urlsafe(32)
  monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN',preview_token)
  monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN',write_token)
  monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PORT',str(config['port']))
  monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PASSWORD',config['password'])
  agent_api_client=TestClient(agent_app,base_url='http://127.0.0.1',client=('127.0.0.1',12345))
  desired={'width':640,'height':360,'fps_numerator':15,'fps_denominator':1}
  profile_response=client.post('/api/v1/stream-profiles',json={'name':'Synthetic agent test','platform':'custom',**desired})
  if profile_response.status_code!=201:raise RuntimeError('agent profile creation failed')
  profile=profile_response.json()
  def agent_preview(item):
   response=agent_api_client.post(f'/api/v1/stream-profiles/{item["id"]}/obs-video/preview',headers={'Authorization':'Bearer '+preview_token},json={'expected_revision':item['revision']})
   if response.status_code!=200 or not response.json().get('ticket'):raise RuntimeError('agent preview failed')
   return response.json()
  def agent_write(item):
   response=agent_api_client.post('/api/v1/stream-profiles/obs-video/apply',headers={'Authorization':'Bearer '+write_token},json={'ticket':item['ticket'],'confirmed':True})
   if response.status_code!=200:raise RuntimeError('agent apply failed')
   return response.json()['result']
  first=agent_preview(profile);changed=agent_write(first);old=first['obs']['video']
  if changed.get('outcome') not in ('applied','unchanged'):raise RuntimeError('agent video change failed')
  original={key:old[key] for key in ('width','height','fps_numerator','fps_denominator')}
  original_response=client.post('/api/v1/stream-profiles',json={'name':'Synthetic original','platform':'custom',**original})
  if original_response.status_code!=201:raise RuntimeError('agent restore profile failed')
  restored=agent_write(agent_preview(original_response.json()))
  if restored.get('outcome') not in ('applied','unchanged') or restored.get('video')!=old:raise RuntimeError('agent restore failed')
  product_video={'changed':changed.get('outcome'),'restored':restored.get('outcome'),
                 'before':old,'after':changed.get('video'),'restored_video':restored.get('video'),'agent_api':True}
 product_stream=None
 if os.environ.get('RUN_NEWSRS_STREAM_CONTROL')=='1':
  av_stream=os.environ.get('RUN_NEWSRS_AV_STREAM')=='1'
  if av_stream:
   if not visual_value.get('audio_name') or not managed_started:raise RuntimeError('managed audio source unavailable')
   audio_off_result=product_scene_control('audio_off')
   asyncio.run(set_synthetic_item(config['port'],config['password'],visual_value['scene_name'],'NewsRS synthetic color control',False))
  with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as s:
   s.bind(('127.0.0.1',0));receiver_port=s.getsockname()[1]
  capture=Path('/work/home/synthetic-stream.mkv')
  receiver_output=['-map','0:v:0','-map','0:a:0','-c','copy','-progress','pipe:1','-f','matroska',str(capture)] if av_stream else ['-map','0:v:0','-progress','pipe:1','-f','null','-']
  receiver=subprocess.Popen(['/usr/bin/ffmpeg','-nostdin','-v','error','-listen','1','-i',f'rtmp://127.0.0.1:{receiver_port}/live/newsrs-synthetic',
      *receiver_output],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True)
  for _ in range(100):
   if receiver.poll() is not None:raise RuntimeError('synthetic receiver exited')
   lines=Path('/proc/net/tcp').read_text().splitlines()[1:]
   if any(line.split()[1].endswith(':'+format(receiver_port,'04X')) and line.split()[3]=='0A' for line in lines):break
   time.sleep(.05)
  else:raise RuntimeError('synthetic receiver unavailable')
  asyncio.run(configure_synthetic_stream(config['port'],config['password'],receiver_port))
  credentials={'port':config['port'],'password':config['password']}
  first=client.post('/api/v1/obs/stream-control/preview',json={**credentials,'action':'start'})
  if first.status_code!=200 or not first.json().get('ticket') or first.json().get('destination_checked') is not True:
   raise RuntimeError('Destination preview failed')
  asyncio.run(configure_synthetic_stream(config['port'],config['password'],receiver_port,'newsrs-synthetic-changed'))
  refused=client.post('/api/v1/obs/stream-control/execute',json={**credentials,'action':'start','ticket':first.json()['ticket'],'confirmed':True})
  if refused.status_code!=200 or refused.json().get('outcome')!='conflict':raise RuntimeError('Changed destination was not rejected')
  if any(secret in first.text+refused.text for secret in ('newsrs-synthetic','newsrs-synthetic-changed')):
   raise RuntimeError('Synthetic stream key was returned')
  asyncio.run(configure_synthetic_stream(config['port'],config['password'],receiver_port))
  def control(action):
   preview=client.post('/api/v1/obs/stream-control/preview',json={**credentials,'action':action})
   if preview.status_code!=200 or not preview.json().get('ticket'):raise RuntimeError('stream preview failed: '+str(preview.status_code))
   result=client.post('/api/v1/obs/stream-control/execute',json={**credentials,'action':action,'ticket':preview.json()['ticket'],'confirmed':True})
   if result.status_code!=200:raise RuntimeError('stream operation failed: '+str(result.status_code))
   return result.json()
  destination_change_rejected=True
  started=control('start')
  if started.get('outcome')!='observed' or started.get('status',{}).get('active') is not True:raise RuntimeError('synthetic stream did not start: '+str(started.get('outcome'))+' windows: '+str([w for w in private_window_titles() if w]))
  if av_stream:
   audio_on_result=product_scene_control('audio_on')
   time.sleep(11)
  else:time.sleep(3)
  stopped=control('stop')
  if stopped.get('outcome')!='observed' or stopped.get('status',{}).get('active') is not False:raise RuntimeError('synthetic stream did not stop: '+str(stopped.get('outcome')))
  try:progress,errors=receiver.communicate(timeout=8)
  except subprocess.TimeoutExpired:raise RuntimeError('synthetic receiver did not finish')
  frames=[int(line.split('=',1)[1]) for line in progress.decode('ascii','replace').splitlines() if line.startswith('frame=') and line.split('=',1)[1].strip().isdigit()]
  product_stream={'start':started['outcome'],'stop':stopped['outcome'],'receiver_exit':receiver.returncode,
                  'received_frames':max(frames,default=0),'stream_inactive_after':not stopped['status']['active'],
                  'resized_scene_used':bool(av_stream and visual_value['scene_name']==mismatch_scene.json()['scene_name']),
                  'fit_outcome':fit_result.json()['outcome'] if av_stream else None}
  if receiver.returncode!=0 or product_stream['received_frames']<=0:raise RuntimeError('synthetic receiver received no frames')
  if av_stream:
   received=inspect_synthetic_capture(capture);product_stream['av_capture']=received
   product_stream['scene_control']=scene_control_result;product_stream['audio_off_control']=audio_off_result;product_stream['audio_on_control']=audio_on_result
   if not received['audio_order_ok'] or not received['video_ok']:raise RuntimeError('synthetic stream audio/video mismatch: '+str(received))
 setup_ok=(bridge_image_matches and status_check_ok and audio.status_code==200 and audio_value.get('outcome')=='audio_unsupported' and visual.status_code==200 and visual_value.get('outcome')=='created')
 pixels=observed.get('pixels') or {};color=observed.get('color_control') or {}
 render_ok=(pixels.get('red_pixels',0)>2000 and color.get('red_pixels',0)>2000 and observed.get('output_active_after') is False)
 requested_paths=[path for path,_ in playlist_requests]
 audio_ok=audio_url is None or (audio_bridge_matches and (observed.get('audio_recording') or {}).get('audio_ok') is True and (not playlist_server or all(f'/{i}.{extension}' in requested_paths for i in (0,1))))
 if os.environ.get('RUN_NEWSRS_AUDIO_REVOKE')=='1':audio_ok=audio_ok and (product_revoked_status==409 if os.environ.get('RUN_NEWSRS_AUDIO_PRODUCT')=='1' else ['/1.ts',409] in playlist_denials)
 if os.environ.get('RUN_NEWSRS_AUDIO_APPEND')=='1':audio_ok=audio_ok and product_append_result is not None and product_append_result['old_segment_status']==200 and product_append_result['old_segment_bytes']>0 and product_append_result['updated_manifest_entries']==3
 if os.environ.get('RUN_NEWSRS_AUDIO_LIVE')=='1':audio_ok=audio_ok and (os.environ.get('RUN_NEWSRS_AUDIO_REVOKE')=='1' or product_append_result is not None) and live_source_control is not None and live_source_control.get('on')=='changed' and live_source_control.get('off')=='changed'
 product_trace=[]
 if os.environ.get('RUN_NEWSRS_AUDIO_PRODUCT')=='1' and audio_bridge is not None:
  os.set_blocking(audio_bridge.stderr.fileno(),False)
  try:trace_text=os.read(audio_bridge.stderr.fileno(),65536).decode('utf-8','replace')
  except BlockingIOError:trace_text=''
  for line in trace_text.splitlines():
   if line.startswith('NEWSRS_TRACE '):
    event=json.loads(line.removeprefix('NEWSRS_TRACE '))
    product_trace.append({'event':event['event'],'index':event['index'],'offset':round(event['monotonic']-audio_activation,3) if audio_activation is not None else None})
 if managed_started:
  stopped=client.post('/api/v1/obs/hls-bridge/stop')
  managed_stopped=stopped.status_code==200 and stopped.json().get('status')=='stopped'
  try:
   with socket.create_connection(('127.0.0.1',int(base.rsplit(':',1)[1])),timeout=2):managed_stopped=False
  except OSError:pass
  managed_started=False
 if managed_visual_started:
  stopped=client.post('/api/v1/obs/visual-bridge/stop')
  managed_visual_stopped=stopped.status_code==200 and stopped.json().get('status')=='stopped'
  try:
   with socket.create_connection(('127.0.0.1',page_port),timeout=2):managed_visual_stopped=False
  except OSError:pass
  managed_visual_started=False
 print(json.dumps({'ok':setup_ok and render_ok and audio_ok and (managed_stopped is not False) and (managed_visual_stopped is not False),'setup_ok':setup_ok,'status_check_ok':status_check_ok,'product_video':product_video,'product_stream':product_stream,'render_ok':render_ok,'audio_test_ok':audio_ok,'audio_bridge_matches':audio_bridge_matches,'audio_outcome':audio_value.get('outcome'),'visual_outcome':visual_value.get('outcome'),
                   'playlist_entries':len(playlist['entries']),'decoder_self_test':decoder_self_test['red_pixels'],'text_layers':text_observation,
                   'bridge_image_matches':bridge_image_matches,'playlist_test_requests':requested_paths,'playlist_denials':playlist_denials,'product_revoked_status':product_revoked_status,'product_append_result':product_append_result,'live_source_control':live_source_control,'product_trace':product_trace,'destination_change_rejected':locals().get('destination_change_rejected'), 'managed_stopped':managed_stopped,'managed_visual_stopped':managed_visual_stopped,
                   'playlist_request_offsets':[[path,round(when-audio_activation,3)] for path,when in playlist_requests] if audio_activation is not None else [],**observed},sort_keys=True))
except Exception as error:
 message=str(error).replace(config['password'],'[redacted]').replace(visual_token,'[redacted]').replace(audio_token,'[redacted]').replace(playlist_token,'[redacted]').replace(playback_token,'[redacted]')
 for secret in (locals().get('preview_token'),locals().get('write_token')):
  if secret:message=message.replace(secret,'[redacted]')
 failure={'ok':False,'error_type':type(error).__name__,'error_message':message[:200]}
 if 'received' in locals():failure['capture_diagnostic']=received
 if 'resized_transform' in locals():failure['resized_transform']=resized_transform
 print(json.dumps(failure,sort_keys=True))
finally:
 if managed_started:client.post('/api/v1/obs/hls-bridge/stop')
 if managed_visual_started:client.post('/api/v1/obs/visual-bridge/stop')
 if playlist_server:playlist_server.shutdown();playlist_server.server_close()
 if product_server:product_server.shutdown();product_server.server_close()
 for process in (receiver,audio_bridge,bridge,agent):
  if process and process.poll() is None:
   process.terminate()
   try:process.wait(timeout=3)
   except subprocess.TimeoutExpired:process.kill();process.wait(timeout=2)
 monkeypatch.undo()

"""


SMOKE = r"""
import signal, subprocess, secrets, time
if not all(result.get(k)==value for k,value in EXPECTED.items()): raise SystemExit('Isolation failed; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_PIPELINE')=='1' and (result.get('pipeline_files_expected') is not True or result.get('pipeline_writable') is not False):
 raise SystemExit('Pipeline snapshot must be read-only and contain only test files; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_VST')=='1' and (os.environ.get('RUN_NEWSRS_AUDIO')!='1' or result.get('vst_mounts_valid') is not True):
 raise SystemExit('VST requires verified read-only test files and audio isolation; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_DIRECT_VST_DIALOG')=='1' and (os.environ.get('RUN_NEWSRS_DIRECT_BRIDGE')!='1' or os.environ.get('RUN_NEWSRS_AUDIO')=='1' or result.get('vst_mounts_valid') is not True):
 raise SystemExit('VST dialog requires verified read-only test files and an isolated direct bridge; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_AUDIO_MANAGED')=='1' and os.environ.get('RUN_NEWSRS_AUDIO_PRODUCT')!='1':
 raise SystemExit('Managed bridge requires isolated product mode; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_AUDIO_PRODUCT')=='1' and os.environ.get('RUN_NEWSRS_AUDIO_HLS_TS')!='1':
 raise SystemExit('Product bridge requires isolated segments; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_AUDIO_REVOKE')=='1' and os.environ.get('RUN_NEWSRS_AUDIO_HLS_TS')!='1':
 raise SystemExit('Revocation requires isolated segments; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_AUDIO_HLS_TS')=='1' and os.environ.get('RUN_NEWSRS_AUDIO_PLAYLIST')!='1':
 raise SystemExit('Segments require isolated playlist; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_AUDIO_PLAYLIST')=='1' and os.environ.get('RUN_NEWSRS_AUDIO')!='1':
 raise SystemExit('Playlist requires isolated audio; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_AUDIO')=='1' and (os.environ.get('RUN_NEWSRS_INTEGRATION')!='1' or os.environ.get('RUN_BROWSER_SOFTWARE')!='1'):
 raise SystemExit('Audio requires isolated software integration; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_STREAM_CONTROL')=='1' and (os.environ.get('RUN_NEWSRS_INTEGRATION')!='1' or os.environ.get('RUN_BROWSER_SOFTWARE')!='1'):
 raise SystemExit('Stream test requires isolated software integration; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_AGENT_VIDEO_APPLY')=='1' and (os.environ.get('RUN_NEWSRS_INTEGRATION')!='1' or os.environ.get('RUN_BROWSER_SOFTWARE')!='1'):
 raise SystemExit('Agent video test requires isolated software integration; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_AV_STREAM')=='1' and (os.environ.get('RUN_NEWSRS_STREAM_CONTROL')!='1' or os.environ.get('RUN_NEWSRS_AUDIO_MANAGED')!='1'):
 raise SystemExit('Combined stream requires isolated managed audio; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_INTEGRATION')=='1' and not (all(result.get(k) is True for k in ('backend_exists','packages_exist','visual_exists')) and all(result.get(k) is False for k in ('backend_writable','packages_writable','visual_writable'))):
 raise SystemExit('Read-only application mounts failed; OBS was not launched.')
if os.environ.get('RUN_NEWSRS_BROKER')=='1' and not (all(result.get(k) is True for k in ('backend_exists','packages_exist')) and all(result.get(k) is False for k in ('backend_writable','packages_writable'))):
 raise SystemExit('Read-only broker mounts failed; OBS was not launched.')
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
if env.get('RUN_NEWSRS_INTEGRATION')=='1' or env.get('RUN_NEWSRS_BROKER')=='1' or env.get('RUN_NEWSRS_DIRECT_BRIDGE')=='1':
 (Path(env['XDG_CONFIG_HOME'])/'obs-studio/user.ini').write_text('[General]\nFirstRun=true\n')
if env.get('RUN_NEWSRS_AUDIO')=='1' or env.get('RUN_NEWSRS_STREAM_CONTROL')=='1':
 (Path(env['XDG_CONFIG_HOME'])/'obs-studio/user.ini').write_text('[General]\nFirstRun=true\n')
 output=Path('/work/home/synthetic-recordings');output.mkdir(mode=0o700)
 profile=Path(env['XDG_CONFIG_HOME'])/'obs-studio/basic/profiles/Untitled';profile.mkdir(parents=True,mode=0o700)
 (profile/'basic.ini').write_text('[General]\nName=Untitled\n[Output]\nMode=Simple\n[SimpleOutput]\nFilePath=/work/home/synthetic-recordings\nRecQuality=Small\nRecEncoder=x264\nRecAudioEncoder=aac\nRecTracks=1\nRecFormat2=mkv\n')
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
           input=json.dumps({'port':port,'password':password,'obs_pid':process.pid})+'\n',stdout=subprocess.PIPE,stderr=subprocess.PIPE,
           text=True,env=env,timeout=90 if env.get('RUN_NEWSRS_AV_STREAM')=='1' or env.get('RUN_NEWSRS_TEXT_LAYERS')=='1' else 50,close_fds=True)
     out['integration_exit_code']=trial.returncode
     if trial.returncode==0 and password not in trial.stdout and password not in trial.stderr:
      out['integration']=json.loads(trial.stdout.splitlines()[-1])
     else:
      out['integration_error']=[line.replace(password,'[redacted]')[:400] for line in trial.stderr.splitlines()[-8:]]
    if env.get('RUN_NEWSRS_BROKER')=='1':
     import select
     broker_code="import sys;sys.path[:0]=['/work/backend','/work/packages'];from newsrs.obs_local_broker import main;sys.argv=['broker','--port',sys.argv[1]];raise SystemExit(main())"
     broker_env=dict(env);broker_env['TMPDIR']='/work/shared'
     broker=subprocess.Popen(['/usr/bin/python3','-I','-S','-c',broker_code,str(port)],
             stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=broker_env,close_fds=True)
     try:
      broker.stdin.write(password+'\n');broker.stdin.close()
      if not select.select([broker.stdout],[],[],15)[0]:raise RuntimeError('Broker did not become ready')
      path=Path(json.loads(broker.stdout.readline())['socket'])
      if path.parent.parent != Path('/work/shared') or path.name != 'status.sock' or not path.is_socket():
       raise RuntimeError('Unexpected broker socket')
      (Path('/work/shared')/'ready.json').write_text(json.dumps({'directory':path.parent.name,'port':port}))
      deadline=time.monotonic()+50
      while time.monotonic()<deadline and not (Path('/work/shared')/'done.json').is_file():
       if broker.poll() is not None:raise RuntimeError('Broker exited early')
       time.sleep(.05)
      done=Path('/work/shared')/'done.json'
      if not done.is_file():raise RuntimeError('Client did not finish')
      reply=json.loads(done.read_text())
      out['broker_test']={'client_finished':reply.get('ok') is True}
     finally:
      if broker.poll() is None:
       broker.terminate()
       try:broker.wait(timeout=5)
       except subprocess.TimeoutExpired:broker.kill();broker.wait(timeout=5)
      out['broker_exit_code']=broker.returncode
      out['broker_socket_removed']=not path.exists() if 'path' in locals() else False
    if env.get('RUN_NEWSRS_DIRECT_BRIDGE')=='1':
     import select
     relay_code=r'''
import asyncio, os, signal, sys
from pathlib import Path
path=Path('/work/shared/obs-relay.sock')
port=int(sys.argv[1])
async def main():
 stop=asyncio.Event()
 asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,stop.set)
 async def handler(reader,writer):
  remote=None
  try:
   rr,remote=await asyncio.open_connection('127.0.0.1',port)
   async def pump(source,target):
    while data:=await source.read(65536):
     target.write(data);await target.drain()
    try:target.write_eof()
    except (OSError,NotImplementedError):pass
   await asyncio.gather(pump(reader,remote),pump(rr,writer))
  except (OSError,ConnectionError):pass
  finally:
   writer.close()
   if remote:remote.close()
 server=await asyncio.start_unix_server(handler,path=str(path))
 os.chmod(path,0o600)
 print('ready',flush=True)
 try:await stop.wait()
 finally:
  server.close();await server.wait_closed();path.unlink(missing_ok=True)
asyncio.run(main())
'''
     relay=subprocess.Popen(['/usr/bin/python3','-I','-S','-c',relay_code,str(port)],
             stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env,close_fds=True)
     try:
      if not select.select([relay.stdout],[],[],15)[0] or relay.stdout.readline().strip()!='ready':
       raise RuntimeError('Isolated relay did not become ready')
      ready=Path('/work/shared')/'ready.json'
      fd=os.open('/work/shared/ready.tmp',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
      with os.fdopen(fd,'w') as output:json.dump({'port':port,'password':password},output)
      os.replace('/work/shared/ready.tmp',ready)
      deadline=time.monotonic()+50
      while time.monotonic()<deadline and not (Path('/work/shared')/'done.json').is_file():
       if relay.poll() is not None:raise RuntimeError('Relay exited early')
       marker=Path('/work/shared/vst-map-request')
       if env.get('RUN_NEWSRS_DIRECT_VST_DIALOG')=='1' and marker.is_file():
        maps=Path('/proc/'+str(process.pid)+'/maps').read_text()
        libraries={name:'/work/vst/'+name in maps for name in ('compressor-stereo.so','liblsp-plugins-vst2.so')}
        logfile.flush()
        diagnostics=[line.replace(password,'[redacted]')[:300] for line in log.read_text(errors='replace').splitlines() if any(term in line.lower() for term in ('vst','lsp','library','shared object'))][-15:]
        temporary=Path('/work/shared/vst-maps.tmp');temporary.write_text(json.dumps({'mapped':all(libraries.values()),'libraries':libraries,'diagnostics':diagnostics}))
        os.replace(temporary,Path('/work/shared/vst-maps.json'))
        marker.unlink()
       time.sleep(.05)
      done=Path('/work/shared')/'done.json'
      if not done.is_file():raise RuntimeError('Client did not finish')
      out['direct_test']={'client_finished':json.loads(done.read_text()).get('ok') is True}
      if env.get('RUN_NEWSRS_DIRECT_VST_DIALOG')=='1':
       evidence=Path('/work/shared/vst-maps.json')
       out['direct_test']['verified_vst_mapped']=evidence.is_file() and json.loads(evidence.read_text()).get('mapped') is True
     finally:
      if relay.poll() is None:
       relay.terminate()
       try:relay.wait(timeout=5)
       except subprocess.TimeoutExpired:relay.kill();relay.wait(timeout=5)
      out['relay_exit_code']=relay.returncode
      out['relay_socket_removed']=not (Path('/work/shared')/'obs-relay.sock').exists()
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
  if not out['client_ok'] or out['obs_exit_code'] != 0:
   out['log_tail']=[line.replace(password,'[redacted]')[:400] for line in log.read_text(errors='replace').splitlines()[-20:]]
  if env.get('RUN_NEWSRS_AUDIO')=='1' and not out.get('integration',{}).get('audio_test_ok'):
   out['audio_diagnostics']=[line.replace(password,'[redacted]')[:400] for line in log.read_text(errors='replace').splitlines() if any(word in line.lower() for word in ('record','ffmpeg','encoder','error','audio','output','x264','mux','fail'))][-50:]
   out['audio_log_tail']=[line.replace(password,'[redacted]')[:400] for line in log.read_text(errors='replace').splitlines()[-100:]]
  if env.get('RUN_NEWSRS_STREAM_CONTROL')=='1' and not out.get('integration',{}).get('ok'):
   out['stream_diagnostics']=[line.replace(password,'[redacted]').replace('newsrs-synthetic','[synthetic]')[:400] for line in log.read_text(errors='replace').splitlines() if any(word in line.lower() for word in ('stream','ffmpeg','encoder','error','output','x264','rtmp','fail'))][-50:]
print(json.dumps(out,sort_keys=True))
"""

def location(ref):
    value = subprocess.check_output(['flatpak', 'info', '--show-location', ref], text=True, timeout=5).strip()
    path = Path(value).resolve(strict=True)
    if not path.is_dir() or not str(path).startswith('/var/lib/flatpak/'):
        raise RuntimeError('Unexpected Flatpak installation path.')
    return path / 'files'


VST_FIXTURE_SOURCE = Path('/tmp/newsrs-vst-spike/extracted/usr/lib/vst/lsp-plugins.vst')
VST_FIXTURE_HASHES = {'compressor-stereo.so':'95db3c8770ee71ab7bb568fc6c320da48320fadef995c3d2f14521bd855fc863',
                      'liblsp-plugins-vst2.so':'36ee44f71d06b28e737c6f4dc882ec4a96f40c78689fff766800748d4ea68a17'}


def prepare_vst_fixture(root):
    """Copy only the two exact, previously verified test binaries."""
    target = root / 'vst-fixture'; target.mkdir(mode=0o700)
    for name, digest in VST_FIXTURE_HASHES.items():
        fd = os.open(VST_FIXTURE_SOURCE / name, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 20 * 1024 * 1024:
                raise RuntimeError('Invalid VST test file.')
            data = stream.read(20 * 1024 * 1024 + 1)
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError('VST test file hash mismatch.')
        path = target / name; path.write_bytes(data); path.chmod(0o400)
    return target


def main():
    pipeline = len(sys.argv) == 3 and sys.argv[1] == '--obs-av-pipeline'
    pipeline_snapshot = None
    if pipeline:
        pipeline_snapshot = Path(sys.argv[2]).resolve(strict=True)
        tmp = Path(tempfile.gettempdir()).resolve(strict=True)
        if (not pipeline_snapshot.is_dir() or not pipeline_snapshot.is_relative_to(tmp)
                or not pipeline_snapshot.parent.name.startswith('newsrs-rss-music-')):
            raise ValueError('Only the synthetic pipeline temporary snapshot is accepted.')
        if {p.name for p in pipeline_snapshot.iterdir()} != {'audio.wav','meta.json','newsrs.sqlite3'}:
            raise ValueError('Unexpected snapshot contents.')
        for name in ('audio.wav','meta.json','newsrs.sqlite3'):
            info = (pipeline_snapshot/name).lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_size > 32*1024*1024:
                raise ValueError('Unsafe snapshot file.')
    if not pipeline and sys.argv[1:] not in ([], ['--negative-control'], ['--obs-version'], ['--obs-smoke'], ['--app-check'], ['--obs-broker'], ['--obs-direct-bridge'], ['--obs-direct-vst-dialog'], ['--obs-integration'], ['--obs-integration-software'], ['--obs-text-layers'], ['--obs-video-apply'], ['--obs-agent-video-apply'], ['--obs-stream-control'], ['--obs-av-stream'], ['--obs-audio'], ['--obs-audio-playlist'], ['--obs-audio-playlist-ts'], ['--obs-audio-playlist-revoke'], ['--obs-audio-hls-bridge'], ['--obs-audio-hls-revoke'], ['--obs-audio-hls-managed'], ['--obs-audio-hls-append'], ['--obs-audio-live'], ['--obs-audio-live-revoke'], ['--obs-audio-live-repeat'], ['--obs-audio-live-skip'], ['--obs-audio-live-edit'], ['--obs-audio-live-title'], ['--obs-audio-live-title-managed'], ['--obs-managed-visual-live-title'], ['--obs-vst'], ['--obs-vst-managed'], ['--vst-negative-control']):
        print('Usage: obs_runtime_isolation.py [--negative-control|--obs-version|--obs-smoke|--app-check|--obs-broker|--obs-direct-bridge|--obs-direct-vst-dialog|--obs-integration|--obs-integration-software|--obs-text-layers|--obs-video-apply|--obs-agent-video-apply|--obs-stream-control|--obs-av-stream|--obs-audio|--obs-audio-playlist|--obs-audio-playlist-ts|--obs-audio-playlist-revoke|--obs-audio-hls-bridge|--obs-audio-hls-revoke|--obs-audio-hls-managed|--obs-audio-hls-append|--obs-audio-live|--obs-audio-live-revoke|--obs-audio-live-repeat|--obs-audio-live-skip|--obs-audio-live-edit|--obs-audio-live-title|--obs-audio-live-title-managed|--obs-managed-visual-live-title|--obs-vst|--obs-vst-managed|--vst-negative-control]', file=sys.stderr)
        return 2
    negative = sys.argv[1:] == ['--negative-control']
    broker_test = sys.argv[1:] == ['--obs-broker']
    vst_dialog = sys.argv[1:] == ['--obs-direct-vst-dialog']
    direct_test = sys.argv[1:] == ['--obs-direct-bridge'] or vst_dialog
    version = sys.argv[1:] == ['--obs-version']
    av_stream = sys.argv[1:] == ['--obs-av-stream'] or pipeline
    visual_managed = sys.argv[1:] == ['--obs-managed-visual-live-title']
    title_managed = sys.argv[1:] == ['--obs-audio-live-title-managed'] or visual_managed
    managed_audio = sys.argv[1:] == ['--obs-audio-hls-managed'] or av_stream or title_managed
    vst_negative = sys.argv[1:] == ['--vst-negative-control']
    vst_managed = sys.argv[1:] == ['--obs-vst-managed']
    vst = sys.argv[1:] == ['--obs-vst'] or vst_managed or vst_negative or vst_dialog
    agent_video_apply = sys.argv[1:] == ['--obs-agent-video-apply']
    video_apply = sys.argv[1:] == ['--obs-video-apply'] or agent_video_apply
    stream_control = sys.argv[1:] == ['--obs-stream-control'] or av_stream
    text_layers = sys.argv[1:] == ['--obs-text-layers']
    append_audio = sys.argv[1:] == ['--obs-audio-hls-append']
    live_audio = sys.argv[1:] in (['--obs-audio-live'], ['--obs-audio-live-revoke'], ['--obs-audio-live-repeat'], ['--obs-audio-live-skip'], ['--obs-audio-live-edit'], ['--obs-audio-live-title']) or title_managed
    live_title = sys.argv[1:] == ['--obs-audio-live-title'] or title_managed
    live_repeat = sys.argv[1:] == ['--obs-audio-live-repeat'] or live_title
    live_skip = sys.argv[1:] == ['--obs-audio-live-skip']
    live_edit = sys.argv[1:] == ['--obs-audio-live-edit']
    product_audio = sys.argv[1:] in (['--obs-audio-hls-bridge'], ['--obs-audio-hls-revoke']) or managed_audio or append_audio or live_audio
    audio_revoke = sys.argv[1:] in (['--obs-audio-playlist-revoke'], ['--obs-audio-hls-revoke'], ['--obs-audio-live-revoke'])
    audio_playlist_ts = sys.argv[1:] == ['--obs-audio-playlist-ts'] or audio_revoke or product_audio
    audio_playlist = sys.argv[1:] == ['--obs-audio-playlist'] or audio_playlist_ts
    audio = sys.argv[1:] == ['--obs-audio'] or audio_playlist or (vst and not vst_dialog)
    software = sys.argv[1:] == ['--obs-integration-software'] or audio or video_apply or stream_control or text_layers
    integration = sys.argv[1:] == ['--obs-integration'] or software
    smoke = sys.argv[1:] == ['--obs-smoke'] or integration or broker_test or direct_test
    app_check = sys.argv[1:] == ['--app-check']
    app = location('com.obsproject.Studio')
    runtime = location('org.freedesktop.Platform/x86_64/26.08')
    mesa = location('org.freedesktop.Platform.GL.default/x86_64/26.08')
    with tempfile.TemporaryDirectory(prefix='newsrs-obs-runtime-check-') as temporary:
        root = Path(temporary); x11 = root / 'x11'; x11.mkdir(mode=0o700)
        if broker_test or direct_test:
            shared = root / 'shared'; shared.mkdir(mode=0o700)
            print(json.dumps({'shared':str(shared)}),flush=True)
        vst_fixture = prepare_vst_fixture(root) if vst else None
        if vst_negative:
            altered = vst_fixture / 'compressor-stereo.so'
            altered.chmod(0o600)
            with altered.open('r+b') as stream:
                first = stream.read(1); stream.seek(0); stream.write(bytes([first[0] ^ 1]))
            altered.chmod(0o400)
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
                if app_check or integration or broker_test:
                    project = Path(__file__).resolve().parents[2]
                    cmd += ['--ro-bind',str(project/'backend'),'/work/backend',
                            '--ro-bind',str(project/'.venv/lib/python3.14/site-packages'),'/work/packages']
                if integration: cmd += ['--ro-bind',str(project/'frontend/visual-dist'),'/work/visual']
                if pipeline:
                    cmd += ['--ro-bind',str(pipeline_snapshot),'/work/pipeline',
                            '--ro-bind',str(Path(__file__).resolve().with_name('audio_similarity.py')),'/work/audio_similarity.py']
                if broker_test or direct_test: cmd += ['--bind',str(shared),'/work/shared']
                if vst:
                    cmd += ['--dir','/work/vst']
                    for name in ('compressor-stereo.so','liblsp-plugins-vst2.so'):
                        cmd += ['--ro-bind',str(vst_fixture/name),'/work/vst/'+name]
                cmd += ['--clearenv','--setenv','PATH','/usr/bin:/app/bin','--setenv','HOME','/work/home',
                        '--setenv','XDG_RUNTIME_DIR','/work/runtime','--setenv','DISPLAY',':87',
                        '--setenv','LD_LIBRARY_PATH','/app/lib:/mesa/lib:/usr/lib/x86_64-linux-gnu',
                        '--setenv','LIBGL_DRIVERS_PATH','/mesa/lib/dri','--setenv','LIBGL_ALWAYS_SOFTWARE','1',
                        '--setenv','__GLX_VENDOR_LIBRARY_NAME','mesa',
                        '--setenv','TEST_PORT',str(port),'--setenv','LANG','C.UTF-8']
                if integration: cmd += ['--setenv','RUN_NEWSRS_INTEGRATION','1']
                if broker_test: cmd += ['--setenv','RUN_NEWSRS_BROKER','1']
                if direct_test: cmd += ['--setenv','RUN_NEWSRS_DIRECT_BRIDGE','1']
                if software: cmd += ['--setenv','RUN_BROWSER_SOFTWARE','1']
                if audio: cmd += ['--setenv','RUN_NEWSRS_AUDIO','1']
                if audio_playlist: cmd += ['--setenv','RUN_NEWSRS_AUDIO_PLAYLIST','1']
                if audio_playlist_ts: cmd += ['--setenv','RUN_NEWSRS_AUDIO_HLS_TS','1']
                if audio_revoke: cmd += ['--setenv','RUN_NEWSRS_AUDIO_REVOKE','1']
                if append_audio: cmd += ['--setenv','RUN_NEWSRS_AUDIO_APPEND','1']
                if live_audio: cmd += ['--setenv','RUN_NEWSRS_AUDIO_LIVE','1']
                if live_repeat: cmd += ['--setenv','RUN_NEWSRS_AUDIO_LIVE_REPEAT','1']
                if live_title: cmd += ['--setenv','RUN_NEWSRS_AUDIO_LIVE_TITLE','1']
                if live_skip: cmd += ['--setenv','RUN_NEWSRS_AUDIO_LIVE_SKIP','1']
                if live_edit: cmd += ['--setenv','RUN_NEWSRS_AUDIO_LIVE_EDIT','1']
                if product_audio: cmd += ['--setenv','RUN_NEWSRS_AUDIO_PRODUCT','1']
                if managed_audio: cmd += ['--setenv','RUN_NEWSRS_AUDIO_MANAGED','1']
                if visual_managed: cmd += ['--setenv','RUN_NEWSRS_VISUAL_MANAGED','1']
                if text_layers: cmd += ['--setenv','RUN_NEWSRS_TEXT_LAYERS','1']
                if vst and not vst_dialog: cmd += ['--setenv','RUN_NEWSRS_VST','1']
                if vst_dialog: cmd += ['--setenv','RUN_NEWSRS_DIRECT_VST_DIALOG','1','--setenv','VST_PATH','/work/vst']
                if vst_managed: cmd += ['--setenv','RUN_NEWSRS_VST_MANAGED','1']
                if video_apply and not agent_video_apply: cmd += ['--setenv','RUN_NEWSRS_VIDEO_APPLY','1']
                if agent_video_apply: cmd += ['--setenv','RUN_NEWSRS_AGENT_VIDEO_APPLY','1']
                if stream_control: cmd += ['--setenv','RUN_NEWSRS_STREAM_CONTROL','1']
                if av_stream: cmd += ['--setenv','RUN_NEWSRS_AV_STREAM','1']
                if pipeline: cmd += ['--setenv','RUN_NEWSRS_PIPELINE','1']
                cmd += ['/usr/bin/python3','-I','-S','-c',CHECK + ('\nEXPECTED=' + repr(EXPECTED) + '\n' + (VERSION if version else APP_CHECK if app_check else ('NEWSRS_EXPERIMENT=' + repr(NEWSRS_EXPERIMENT) + '\n' + SMOKE)) if version or smoke or app_check else '')]
                run=subprocess.run(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                   text=True,timeout=150 if av_stream or text_layers else 100 if smoke else 15,close_fds=True,check=not vst_negative)
                lines=run.stdout.splitlines()
                result=json.loads(lines[0])
                if vst_negative:
                    result['vst_negative_control_pass']=(result.get('vst_mounts_valid') is False and run.returncode != 0
                        and 'VST requires verified read-only test files' in run.stderr
                        and all(result.get(k)==value for k,value in EXPECTED.items()))
                    print(json.dumps(result,ensure_ascii=False,sort_keys=True))
                    return 0 if result['vst_negative_control_pass'] else 1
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
            if pipeline: ok = ok and result.get('pipeline_files_expected') is True and result.get('pipeline_writable') is False
            if broker_test: ok = ok and result['obs_smoke'].get('broker_test',{}).get('client_finished') is True and result['obs_smoke'].get('broker_exit_code') == 0
            if direct_test: ok = ok and result['obs_smoke'].get('direct_test',{}).get('client_finished') is True and result['obs_smoke'].get('relay_exit_code') == 0 and result['obs_smoke'].get('relay_socket_removed') is True
            if vst_dialog: ok = ok and result.get('vst_mounts_valid') is True and result['obs_smoke'].get('direct_test',{}).get('verified_vst_mapped') is True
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
