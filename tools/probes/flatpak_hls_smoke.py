#!/usr/bin/env python3
"""Exercise HLS inside a disposable NewsRS Flatpak and a separate Flatpak client.

The only audio and database content are synthetic. No OBS process, hardware
audio device, stream or user's Flatpak installation is started or changed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import tempfile


APP = 'io.github.LucasHefi.NewsRS'
OBS = 'com.obsproject.Studio'

RUNNER = r'''
import configparser,hashlib,json,math,os,re,shutil,socket,stat,struct,subprocess,sys,tempfile,wave
from pathlib import Path
from unittest.mock import patch
os.environ['NEWSRS_MUSIC_WORKER_MODE']='external'
from fastapi.testclient import TestClient
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue,JobSpec
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.obs_hls_runtime import manager
from newsrs.rss_fetch import FeedResponse
import httpx

with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-hls-data-') as directory:
 root=Path(directory)/'data';root.mkdir(mode=0o700);os.environ['NEWSRS_DATA_DIR']=str(root)
 upgrade_database(root/'newsrs.sqlite3');engine=create_sqlite_engine(root/'newsrs.sqlite3')
 try:
  ffmpeg=shutil.which('ffmpeg')
  if not ffmpeg:raise RuntimeError('FFmpeg is absent from the application runtime')
  ffmpeg_path=Path(ffmpeg).resolve(strict=True)
  if not ffmpeg_path.is_relative_to(Path('/usr')):raise RuntimeError('Unexpected FFmpeg location')
  version=subprocess.run([ffmpeg,'-version'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                         text=True,timeout=5,check=True).stdout.splitlines()[0]
  flatpak_info=configparser.ConfigParser(interpolation=None)
  if not flatpak_info.read('/.flatpak-info'):raise RuntimeError('Flatpak identity unavailable')
  runtime_ref=flatpak_info.get('Application','runtime',fallback='')
  application_name=flatpak_info.get('Application','name',fallback='')
  marker_regular=stat.S_ISREG(Path('/.flatpak-info').lstat().st_mode)
  with TestClient(app,client=('127.0.0.1',12345)) as client:
   def check(response,expected=200):
    if response.status_code!=expected:raise RuntimeError('API status '+str(response.status_code))
    return response.json()
   runtime_choice=client.post('/api/v1/obs/hls-bridge/start',json={'allow_local_clients':True,'ffmpeg_source':'flatpak_runtime'})
   runtime_choice_status=runtime_choice.status_code
   if runtime_choice_status==200:check(client.post('/api/v1/obs/hls-bridge/stop'))
   elif runtime_choice_status!=409:raise RuntimeError('Unexpected runtime choice status')
   feed=check(client.post('/api/v1/feeds',json={'title':'Fiktivní','url':'https://example.org/rss'}),201)
   xml=b'<rss><channel><item><guid>synthetic</guid><title>Zkusebni zprava</title></item></channel></rss>'
   with patch('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml,None,None,url)):
    check(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
   article=check(client.get('/api/v1/articles'))[0]
   check(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'selected'}))
   lyric=check(client.post('/api/v1/lyrics',json={'article_id':article['id'],
       'article_revision_id':article['current_revision_id'],'title':'Zkusebni text','body':'Testovaci text.'}),201)
   lyric=check(client.post(f"/api/v1/lyrics/{lyric['id']}/approval",json={'expected_revision_id':lyric['current']['id']}))
   queue=JobQueue(engine);job,_=queue.enqueue('flatpak-hls-synthetic',JobSpec(lyric['current']['id'],'yue2','synthetic',10,42))
   lease=queue.claim();folder=root/'music-artifacts';folder.mkdir(mode=0o700)
   artifact=folder/(job.id+'.wav')
   with wave.open(str(artifact),'wb') as out:
    out.setparams((2,2,48000,0,'NONE','not compressed'))
    pcm=b''.join(struct.pack('<hh',int(8192*math.sin(2*math.pi*440*i/48000)),
         int(8192*math.sin(2*math.pi*660*i/48000))) for i in range(48000))
    out.writeframes(pcm)
   artifact.chmod(0o600);raw=artifact.read_bytes()
   queue.finish_artifact(job.id,lease.token,hashlib.sha256(raw).hexdigest(),
       {'bytes':len(raw),'frames':48000,'sample_rate':48000,'channels':2,'sample_width':2})
   check(client.post(f'/api/v1/tracks/{job.id}/decisions',json={'decision':'approved','expected_sequence':0}),201)
   check(client.post('/api/v1/playlist/entries',json={'artifact_id':job.id,'expected_revision':0}),201)
   selected_source='flatpak_runtime' if runtime_choice_status==200 else 'system'
   started=check(client.post('/api/v1/obs/hls-bridge/start',json={'allow_local_clients':True,'ffmpeg_source':selected_source}))
   if started['status']!='running':raise RuntimeError('Bridge failed to start')
   port=started['port']
   if check(client.get('/api/v1/obs/hls-bridge/check-playlist'))!={'state':'ready','revision':1,'entries':1}:
    raise RuntimeError('Bridge check failed')
   with httpx.Client(trust_env=False,timeout=30) as http:
    base=f'http://127.0.0.1:{port}'
    manifest=http.get(base+'/hls/index.m3u8')
    paths=[line for line in manifest.text.splitlines() if line.startswith('/hls/')]
    if manifest.status_code!=200 or len(paths)!=1:raise RuntimeError('Invalid manifest')
    segment=http.get(base+paths[0])
    if segment.status_code!=200 or not segment.content or segment.content[0]!=0x47 or len(segment.content)%188:
     raise RuntimeError('Invalid transport stream')
    print(json.dumps({'phase':'ready','port':port,'segment':paths[0],
          'segment_sha256':hashlib.sha256(segment.content).hexdigest(),'segment_bytes':len(segment.content),
          'ffmpeg_version':version,'ffmpeg_sha256':hashlib.sha256(ffmpeg_path.read_bytes()).hexdigest(),
          'runtime_ref':runtime_ref,'application_name':application_name,'marker_regular':marker_regular,
          'runtime_choice_status':runtime_choice_status,'selected_source':selected_source}),flush=True)
    if sys.stdin.readline().strip()!='revoke':raise RuntimeError('Invalid test control')
    check(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'rejected'}))
    if check(client.get('/api/v1/obs/hls-bridge/check-playlist'))!={'state':'not_ready'}:
     raise RuntimeError('Revoked playlist reported ready')
    if http.get(base+paths[0]).status_code!=409:raise RuntimeError('Revoked segment remained available')
    print(json.dumps({'phase':'revoked','check':'not_ready','segment_status':409}),flush=True)
    if sys.stdin.readline().strip()!='stop':raise RuntimeError('Invalid test control')
   if check(client.post('/api/v1/obs/hls-bridge/stop'))['status']!='stopped':raise RuntimeError('Bridge did not stop')
   if check(client.get('/api/v1/obs/hls-bridge/check-playlist'))!={'state':'stopped'}:raise RuntimeError('Wrong stop status')
   try:
    with socket.create_connection(('127.0.0.1',port),timeout=.5):raise RuntimeError('Listener remained open')
   except (ConnectionRefusedError,TimeoutError):pass
   print(json.dumps({'phase':'stopped','listener_closed':True}),flush=True)
 finally:
  manager.close();engine.dispose()
'''

CLIENT = r'''
import array,hashlib,json,math,subprocess,sys,urllib.error,urllib.request
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
url=sys.argv[1]; mode=sys.argv[2]
try:
 with opener.open(url,timeout=5) as response:
  body=response.read(32*1024*1024+1)
  if len(body)>32*1024*1024:raise RuntimeError('Response too large')
  result={'status':response.status,'bytes':len(body),'sha256':hashlib.sha256(body).hexdigest()}
except urllib.error.HTTPError as error:
 result={'status':error.code,'bytes':0}
except (urllib.error.URLError,TimeoutError,OSError):
 result={'status':None,'bytes':0}
if mode=='isolated' and result['status'] is not None:raise RuntimeError('Network isolation did not block loopback')
if mode=='decode':
 if result['status']!=200:raise RuntimeError('Audio segment was unavailable')
 decoded=subprocess.run(['/usr/bin/ffmpeg','-nostdin','-v','error','-protocol_whitelist','pipe',
     '-f','mpegts','-i','pipe:0','-map','0:a:0','-ac','2','-ar','48000','-f','s16le','pipe:1'],
     input=body,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=30,check=True).stdout
 if len(decoded)<48000*4 or len(decoded)%4:raise RuntimeError('Decoded audio is incomplete')
 samples=array.array('h');samples.frombytes(decoded)
 if sys.byteorder!='little':samples.byteswap()
 def power(channel,freq):
  values=samples[channel:2*48000:2]
  cosine=sum(value*math.cos(2*math.pi*freq*i/48000) for i,value in enumerate(values))
  sine=sum(value*math.sin(2*math.pi*freq*i/48000) for i,value in enumerate(values))
  return cosine*cosine+sine*sine
 if not (power(0,440)>4*power(0,660) and power(1,660)>4*power(1,440)):
  raise RuntimeError('Decoded stereo channels do not contain the expected tones')
 result['decoded_frames']=len(decoded)//4
 result['stereo_tones_verified']=True
print(json.dumps(result))
'''


def read_event(process, timeout=90):
    ready, _, _ = select.select([process.stdout], [], [], timeout)
    if not ready:
        raise RuntimeError('Testovací Flatpak neodpověděl v časovém limitu.')
    line = process.stdout.readline(65537)
    if not line or len(line) > 65536:
        raise RuntimeError('Testovací Flatpak skončil bez platné odpovědi.')
    value = json.loads(line)
    if not isinstance(value, dict):
        raise RuntimeError('Neplatná odpověď testovacího Flatpaku.')
    return value


def stop(process):
    if process is None:
        return
    if process.poll() is None:
        try: os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError: pass
        try: process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
    if process.stdin: process.stdin.close()
    if process.stdout: process.stdout.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--expected-sha256',required=True)
    parser.add_argument('--run-synthetic-local',action='store_true')
    parser.add_argument('--require-runtime-choice',action='store_true')
    args=parser.parse_args()
    if not args.run_synthetic_local:
        parser.error('Pass --run-synthetic-local to run the disposable test.')
    bundle=args.bundle.resolve(strict=True)
    digest=hashlib.sha256(bundle.read_bytes()).hexdigest()
    if not re.fullmatch('[a-f0-9]{64}',args.expected_sha256) or digest!=args.expected_sha256:
        parser.error('Bundle hash does not match.')
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-hls-') as directory:
        root=Path(directory)
        names=('home','data','config','cache','runtime','installation')
        paths={name:root/name for name in names}
        for path in paths.values():path.mkdir(mode=0o700)
        env={'HOME':str(paths['home']),'XDG_DATA_HOME':str(paths['data']),'XDG_CONFIG_HOME':str(paths['config']),
             'XDG_CACHE_HOME':str(paths['cache']),'XDG_RUNTIME_DIR':str(paths['runtime']),
             'FLATPAK_USER_DIR':str(paths['installation']),'DBUS_SESSION_BUS_ADDRESS':'unix:path=/nonexistent',
             'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related','--no-deps',
                        '--assumeyes',str(bundle)],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE,check=True,timeout=90)
        location=subprocess.run(['flatpak','info','--user','--show-location',APP,'prototype'],env=env,
                                capture_output=True,text=True,check=True,timeout=20).stdout.strip()
        if not Path(location).resolve().is_relative_to(paths['installation'].resolve()):
            raise RuntimeError('Testovací aplikace není v oddělené instalaci.')
        obs_commit=subprocess.run(['flatpak','info','--system','--show-commit',OBS],env=env,
                                  capture_output=True,text=True,check=True,timeout=20).stdout.strip()
        if not re.fullmatch('[a-f0-9]{64}',obs_commit):
            raise RuntimeError('Nelze ověřit verzi testovacího OBS Flatpaku.')
        common=['--sandbox','--no-session-bus','--nodevice=all','--nosocket=wayland','--nosocket=x11',
                '--nosocket=fallback-x11','--nosocket=pulseaudio']
        command=['flatpak','run','--user','--branch=prototype',*common,'--share=network',
                 '--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3',APP,'-c',RUNNER]
        process=None
        with tempfile.TemporaryFile(mode='w+t') as errors:
            try:
                process=subprocess.Popen(command,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                         stderr=errors,text=True,start_new_session=True,bufsize=1)
                ready=read_event(process)
                port=ready.get('port'); segment=ready.get('segment')
                if (ready.get('phase')!='ready' or type(port) is not int or not 1<=port<=65535
                        or not isinstance(segment,str) or not re.fullmatch(r'/hls/1/0/[0-9a-f-]{36}\.ts',segment)
                        or not re.fullmatch(r'[a-f0-9]{64}',ready.get('segment_sha256',''))
                        or ready.get('application_name')!=APP
                        or ready.get('marker_regular') is not True
                        or ready.get('runtime_ref')!='runtime/org.freedesktop.Platform/x86_64/26.08'
                        or (args.require_runtime_choice and (ready.get('runtime_choice_status')!=200
                            or ready.get('selected_source')!='flatpak_runtime'))):
                    raise RuntimeError('Neplatný výsledek zkušebního mostu.')
                url=f'http://127.0.0.1:{port}{segment}'
                def client(network,mode):
                    run=['flatpak','run','--system',*common,network,'--command=python3',OBS,'-c',CLIENT,url,mode]
                    result=subprocess.run(run,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,
                                          check=True,timeout=45)
                    return json.loads(result.stdout)
                isolated=client('--unshare=network','isolated')
                shared=client('--share=network','decode')
                if (isolated['status'] is not None or shared['status']!=200 or
                    shared['sha256']!=ready['segment_sha256'] or shared['bytes']!=ready['segment_bytes']
                    or shared.get('stereo_tones_verified') is not True):
                    raise RuntimeError('Spojení mezi zkušebními Flatpaky neodpovídá očekávání.')
                process.stdin.write('revoke\n');process.stdin.flush()
                revoked=read_event(process)
                if revoked!={'phase':'revoked','check':'not_ready','segment_status':409}:
                    raise RuntimeError('Odvolání zdroje selhalo.')
                after=client('--share=network','shared')
                if after['status']!=409:
                    raise RuntimeError('Oddělený klient po odvolání získal další audio.')
                process.stdin.write('stop\n');process.stdin.flush()
                done=read_event(process)
                if done!={'phase':'stopped','listener_closed':True} or process.wait(timeout=30)!=0:
                    raise RuntimeError('Zkušební most se neukončil.')
                print(json.dumps({'bundle_sha256':digest,'obs_flatpak_commit':obs_commit,
                    'ffmpeg_version':ready['ffmpeg_version'],'ffmpeg_sha256':ready['ffmpeg_sha256'],
                    'runtime_ref':ready['runtime_ref'],'application_name':ready['application_name'],'marker_regular':True,
                    'runtime_choice_status':ready['runtime_choice_status'],'selected_source':ready['selected_source'],
                    'segment_sha256':ready['segment_sha256'],'segment_bytes':ready['segment_bytes'],
                    'newsrs_flatpak_hls':True,'isolated_second_flatpak_blocked':True,
                    'shared_second_flatpak_received_audio':True,'decoded_frames':shared['decoded_frames'],
                    'stereo_tones_verified':True,'source_revocation_refused':True,
                    'listener_closed':True,'actual_obs_started':False,'synthetic_data':True,
                    'system_installation':False},indent=2))
            except Exception:
                errors.seek(0)
                detail=errors.read()[-3000:]
                if detail:print(detail,file=__import__('sys').stderr)
                raise
            finally:
                stop(process)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
