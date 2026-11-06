#!/usr/bin/env python3
"""Disposable Flatpak UI -> host watcher -> ACE-Step GPU integration probe."""
import argparse
import hashlib
import httpx
import json
import os
from pathlib import Path
import re
import select
import signal
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.music_watch_status import observe
from newsrs.rss_fetch import FeedResponse
from flatpak_bundle_gpu import GPU_UI_SERVER

APP_ID='io.github.LucasHefi.NewsRS'


def terminate_with_cleanup(signum, _frame):
    raise SystemExit(128+signum)


def checked(path,digest):
    path=path.resolve(strict=True)
    if not re.fullmatch('[0-9a-f]{64}',digest) or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
        raise ValueError('Package hash mismatch')
    return path


def approved_playlist_entry(data,client,result):
    """Independently verify the browser's changes in this disposable database."""
    response=client.get('/api/v1/playlist')
    if response.status_code!=200:raise RuntimeError('Playlist unavailable')
    entries=response.json()['entries']
    if len(entries)!=1 or not entries[0]['approved'] or entries[0]['artifact_id']!=result['job_id']:
        with sqlite3.connect(data/'newsrs.sqlite3') as database:
            database_count=database.execute('SELECT count(*) FROM playlist_entries').fetchone()[0]
        raise RuntimeError('Unexpected synthetic playlist: '+json.dumps({'count':len(entries),
            'approved':[entry.get('approved') for entry in entries],
            'matched_job':[entry.get('artifact_id')==result['job_id'] for entry in entries],
            'database_count':database_count,'data_directory_matches_environment':os.environ.get('NEWSRS_DATA_DIR')==str(data)}))
    entry=entries[0]
    if not re.fullmatch('[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',entry['artifact_id']):
        raise RuntimeError('Invalid synthetic artifact identifier')
    return entry


def test_generated_audio_in_isolated_obs(data,client,result):
    """Copy only this probe's synthetic, approved playlist into a private OBS test."""
    from rss_music_pipeline import test_isolated_obs
    entry=approved_playlist_entry(data,client,result)
    audio=client.get('/api/v1/playlist/entries/'+entry['id']+'/audio')
    if audio.status_code!=200:raise RuntimeError('Approved playlist audio unavailable')
    digest=hashlib.sha256(audio.content).hexdigest()
    artifact=data/'music-artifacts'/(entry['artifact_id']+'.wav')
    if hashlib.sha256(artifact.read_bytes()).hexdigest()!=digest:raise RuntimeError('Playlist audio differs from generated artifact')
    with tempfile.TemporaryDirectory(prefix='newsrs-rss-music-') as temporary:
        root=Path(temporary)
        with sqlite3.connect(data/'newsrs.sqlite3') as source,sqlite3.connect(root/'newsrs.sqlite3') as target:
            source.backup(target)
        reference=root/'reference.wav';reference.write_bytes(audio.content);reference.chmod(0o600)
        return test_isolated_obs(root,reference,entry['artifact_id'],entry['id'],digest)


def test_generated_audio_in_flatpak_hls(data,client,result,origin,article_id,base,env,obs_callback=None):
    """Exercise the packaged bridge with this probe's approved GPU-generated WAV."""
    if not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}',origin):raise RuntimeError('Unexpected test UI origin')
    entry=approved_playlist_entry(data,client,result)
    audio=client.get('/api/v1/playlist/entries/'+entry['id']+'/audio')
    if audio.status_code!=200:raise RuntimeError('Approved playlist audio unavailable')
    digest=hashlib.sha256(audio.content).hexdigest()
    artifact=data/'music-artifacts'/(entry['artifact_id']+'.wav')
    if hashlib.sha256(artifact.read_bytes()).hexdigest()!=digest:raise RuntimeError('Playlist audio differs from generated artifact')
    code="""import subprocess,sys
from newsrs.ffmpeg_audio import hls_encode_command
result=subprocess.run(hls_encode_command('/usr/bin/ffmpeg',0),input=sys.stdin.buffer.read(),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60,check=True)
sys.stdout.buffer.write(result.stdout)
"""
    reference=subprocess.run([*base,code],env=env,input=audio.content,stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE,timeout=90,check=True).stdout
    with httpx.Client(trust_env=False,timeout=60) as http:
        start=http.post(origin+'/api/v1/obs/hls-bridge/start',json={'allow_local_clients':True,'ffmpeg_source':'flatpak_runtime'})
        if start.status_code!=200 or start.json().get('status')!='running':raise RuntimeError('Packaged Flatpak HLS bridge did not start')
        try:
            port=start.json().get('port')
            if type(port) is not int or not 1<=port<=65535:raise RuntimeError('Invalid HLS port')
            bridge=f'http://127.0.0.1:{port}'
            manifest=http.get(bridge+'/hls/index.m3u8')
            segments=[line for line in manifest.text.splitlines() if line.startswith('/hls/')]
            if manifest.status_code!=200 or len(segments)!=1 or not re.fullmatch(r'/hls/[0-9]+/0/[0-9a-f-]{36}\.ts',segments[0]):
                raise RuntimeError('Unexpected HLS manifest')
            segment=http.get(bridge+segments[0])
            if segment.status_code!=200 or not reference or segment.content!=reference:
                raise RuntimeError('HLS audio differs from independent Flatpak runtime encoding')
            obs = obs_callback(port, segments[0], artifact) if obs_callback else None
            revoke=http.post(origin+'/api/v1/articles/'+article_id+'/decision',json={'decision':'rejected'})
            if revoke.status_code!=200:raise RuntimeError('Synthetic source rejection failed')
            manifest_after=http.get(bridge+'/hls/index.m3u8');segment_after=http.get(bridge+segments[0])
            if manifest_after.status_code!=409 or segment_after.status_code!=409:
                raise RuntimeError('Revoked synthetic source still accessible')
            return {'packaged_flatpak_hls':True,'runtime_ffmpeg':'flatpak_runtime',
                    'source_audio_sha256':digest,'segment_sha256':hashlib.sha256(reference).hexdigest(),
                    'segment_bytes':len(reference),'independent_encoding_matches':True,
                    'revoked_manifest_status':manifest_after.status_code,'revoked_segment_status':segment_after.status_code,
                    'direct_isolated_obs':obs}
        finally:
            stopped=http.post(origin+'/api/v1/obs/hls-bridge/stop')
            if stopped.status_code!=200 or stopped.json().get('status')!='stopped':
                raise RuntimeError('Packaged Flatpak HLS bridge did not stop cleanly')


def main():
    signal.signal(signal.SIGTERM,terminate_with_cleanup)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-gpu',action='store_true')
    parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--bundle-sha256',required=True)
    parser.add_argument('--deb',type=Path,required=True);parser.add_argument('--deb-sha256',required=True)
    parser.add_argument('--upstream',type=Path,required=True);parser.add_argument('--chromium',type=Path,required=True)
    parser.add_argument('--long-run',action='store_true',help='Use a longer synthetic task for concurrent integration measurements.')
    parser.add_argument('--long-steps',type=int,choices=range(1,65),default=32,
                        help='Number of steps for the longer synthetic task (default: 32).')
    parser.add_argument('--observe-phases',action='store_true',help='Observe ACE-Step phases in the packaged UI API.')
    parser.add_argument('--test-isolated-obs',action='store_true',help='Also use isolated OBS with a local-only receiver and synthetic data.')
    parser.add_argument('--test-flatpak-hls',action='store_true',help='Exercise the packaged HLS bridge and reject its synthetic source.')
    args=parser.parse_args()
    if not args.run_synthetic_gpu or not args.upstream.is_absolute() or not args.chromium.is_absolute():
        parser.error('Explicit GPU flag and absolute upstream and Chromium paths required')
    if args.test_isolated_obs and args.test_flatpak_hls:
        parser.error('OBS and source-revocation checks require separate synthetic runs.')
    if args.observe_phases and not args.long_run:
        parser.error('Phase observation requires --long-run.')
    if args.long_steps != 32 and not args.long_run:
        parser.error('A custom step count requires --long-run.')
    bundle=checked(args.bundle,args.bundle_sha256);deb=checked(args.deb,args.deb_sha256)
    real_home=Path.home()
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-ace-') as temporary:
        root=Path(temporary);data=root/('private-data-'+'x'*90)
        home,xdg,config,cache,runtime,installation,extract,commands=(root/name for name in
            ('home','xdg','config','cache','runtime','installation','deb','commands'))
        for path in (data,home,xdg,config,cache,runtime,installation,extract,commands):path.mkdir(mode=0o700)
        if len(os.fsencode(str(data)))<=108:raise RuntimeError('Long-path fixture is not long enough')
        env={'HOME':str(home),'XDG_DATA_HOME':str(xdg),'XDG_CONFIG_HOME':str(config),'XDG_CACHE_HOME':str(cache),
             'XDG_RUNTIME_DIR':str(runtime),'FLATPAK_USER_DIR':str(installation),'DBUS_SESSION_BUS_ADDRESS':'unix:path=/nonexistent',
             'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related','--no-deps','--assumeyes',str(bundle)],
                       env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=90)
        location=subprocess.run(['flatpak','info','--user','--show-location',APP_ID,'prototype'],env=env,
                                capture_output=True,text=True,check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(installation.resolve()):raise RuntimeError('Unexpected installation')
        subprocess.run(['dpkg-deb','--extract',str(deb),str(extract)],check=True)
        zenity=commands/'zenity';zenity.write_text('''#!/bin/sh
case "$1" in
 --info) : > "$TEST_DIR/companion-ready"; while [ ! -e "$TEST_DIR/companion-stop" ]; do /bin/sleep 0.05; done;;
 --error) printf "%s" "$*" > "$TEST_DIR/companion-error";;
esac
''');zenity.chmod(0o755)
        base=['flatpak','run','--user','--branch=prototype','--sandbox','--no-session-bus','--share=network',
              '--nodevice=all','--nosocket=x11','--nosocket=wayland','--nosocket=pulseaudio',
              f'--filesystem={data}:rw',f'--env=NEWSRS_DATA_DIR={data}','--env=NEWSRS_MUSIC_WORKER_MODE=external',
              '--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3',APP_ID,'-c']
        check='import os,sys;print("visible" if os.path.exists(sys.argv[1]) else "hidden")'
        visible=subprocess.run([*base,check,str(args.upstream)],env=env,capture_output=True,text=True,check=True,timeout=30)
        if visible.stdout.strip()!='hidden':raise RuntimeError('Host checkout unexpectedly visible in Flatpak')
        with patch.dict(os.environ,{'NEWSRS_DATA_DIR':str(data)}):
            os.environ.pop('NEWSRS_ACESTEP_ROOT',None)
            upgrade_database(data/'newsrs.sqlite3')
            client=TestClient(app,client=('127.0.0.1',1234))
            def expect(response,status=200):
                if response.status_code!=status:raise RuntimeError('Fixture status '+str(response.status_code))
                return response.json()
            feed=expect(client.post('/api/v1/feeds',json={'title':'Fiktivní zdroj','url':'https://example.org/rss'}),201)
            xml=b'<rss><channel><item><guid>ace-flatpak</guid><title>Fiktivni zprava</title></item></channel></rss>'
            with patch('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml,None,None,url)):
                expect(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
            article=expect(client.get('/api/v1/articles'))[0]
            expect(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'selected'}))
            lyric=expect(client.post('/api/v1/lyrics',json={'article_id':article['id'],'article_revision_id':article['current_revision_id'],
                'title':'Fiktivní píseň','body':'[Verse]\nRáno se město probouzí\nnový den oknem prochází\n'}),201)
            lyric=expect(client.post(f"/api/v1/lyrics/{lyric['id']}/approval",json={'expected_revision_id':lyric['current']['id']}))
            no_host='''import json,sys\nfrom fastapi.testclient import TestClient\nfrom newsrs.main import app\nc=TestClient(app,client=('127.0.0.1',1234))\nr=c.post('/api/v1/music/acestep/settings',json={'root':sys.argv[1],'expected_token':None,'confirmed':True})\nprint(json.dumps({'status':r.status_code}))\n'''
            rejected=subprocess.run([*base,no_host,str(args.upstream)],env=env,capture_output=True,text=True,check=True,timeout=30)
            if json.loads(rejected.stdout)['status']!=409 or (data/'acestep-runtime.json').exists():
                raise RuntimeError('Settings were accepted without host watcher')
            worker_env={'HOME':str(real_home),'PATH':f'{commands}:/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8',
                        'TEST_DIR':str(root),'PYTHONDONTWRITEBYTECODE':'1'}
            worker=None;ui=None;done=threading.Event();saw_cuda=[]
            def monitor():
                while not done.wait(.2):
                    for path in (data/'music-staging').glob('*/worker.log'):
                        try:
                            if b'DiT diffusion via PyTorch (cuda)' in path.read_bytes():saw_cuda.append(True);return
                        except OSError:pass
            observer=threading.Thread(target=monitor,daemon=True);observer.start()
            try:
                worker=subprocess.Popen([str(extract/'usr/bin/newsrs-prototype'),'flatpak-worker','--data-dir',str(data)],
                    env=worker_env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True,start_new_session=True)
                deadline=time.monotonic()+25
                while observe(data)['state']!='recent' or not (root/'companion-ready').exists():
                    if worker.poll() is not None:
                        diagnostic = (root/'companion-error').read_text(errors='replace')[-1000:] if (root/'companion-error').exists() else ''
                        raise RuntimeError('Host watcher exited: '+worker.stderr.read()[-1000:]+' '+diagnostic)
                    if time.monotonic()>deadline:raise RuntimeError('Host watcher not ready')
                    time.sleep(.05)
                invalid=subprocess.run([*base,no_host,'/synthetic-no-such-acestep'],env=env,
                                       capture_output=True,text=True,check=True,timeout=30)
                if json.loads(invalid.stdout)['status']!=409 or (data/'acestep-runtime.json').exists():
                    raise RuntimeError('Invalid host environment was accepted')
                ui=subprocess.Popen([*base,GPU_UI_SERVER],env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE,text=True,start_new_session=True)
                ready,_,_=select.select([ui.stdout],[],[],40)
                if not ready:raise RuntimeError('Flatpak UI did not start')
                line=ui.stdout.readline()
                if not line:raise RuntimeError('Flatpak UI failed: '+ui.stderr.read()[-1000:])
                settings=json.loads(line);settings.update({'chromium':str(args.chromium),'upstream':str(args.upstream),
                                                            'lyric_id':lyric['id'],'expected_mode':'external',
                                                            'duration':45 if args.long_run else 10,
                                                            'steps':args.long_steps if args.long_run else 8,
                                                            'observe_phase':args.observe_phases})
                browser=subprocess.Popen(['node',str(Path(__file__).with_name('acestep_music_browser.cjs')),json.dumps(settings)],
                                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,start_new_session=True)
                try:browser_stdout,browser_stderr=browser.communicate(timeout=240)
                finally:
                    if browser.poll() is None:
                        try:os.killpg(browser.pid,signal.SIGTERM)
                        except ProcessLookupError:pass
                        try:browser.communicate(timeout=10)
                        except subprocess.TimeoutExpired:
                            try:os.killpg(browser.pid,signal.SIGKILL)
                            except ProcessLookupError:pass
                            browser.communicate(timeout=10)
                if browser.returncode:
                    logs=list((data/'music-staging').glob('*/worker.log'))
                    detail=logs[0].read_text(errors='replace')[-2500:] if logs else ''
                    raise RuntimeError('Browser failed: '+browser_stderr[-1500:]+'\n'+detail)
                result=json.loads(browser_stdout)
                if not result.get('ok') or not saw_cuda:raise RuntimeError('CUDA or browser result not confirmed')
                flatpak_hls=(test_generated_audio_in_flatpak_hls(data,client,result,settings['origin'],article['id'],base,env)
                             if args.test_flatpak_hls else None)
                ui.communicate(input='done\n',timeout=20)
                if ui.returncode:raise RuntimeError('UI did not exit cleanly')
                (root/'companion-stop').touch();worker.wait(timeout=35)
                if worker.returncode!=0 or observe(data)['state']!='offline' or list(data.glob('.ace-*.sock')):
                    raise RuntimeError('Watcher or its socket did not stop cleanly')
                approved_playlist_entry(data,client,result)
                isolated_obs=test_generated_audio_in_isolated_obs(data,client,result) if args.test_isolated_obs else None
                result.update(bundle_sha256=args.bundle_sha256,deb_sha256=args.deb_sha256,
                    disposable_installation=True,system_installed=False,synthetic_data=True,
                    host_checkout_hidden_from_flatpak=True,watcher_required_for_settings=True,invalid_host_path_rejected=True,
                    host_worker_separate=True,cuda_diffusion_marker_observed=True,watcher_stopped=True,
                    long_data_path=True,requested_duration_seconds=45 if args.long_run else 10,
                    requested_steps=args.long_steps if args.long_run else 8,user_license_acknowledgment=False,
                    isolated_obs_local_only=isolated_obs,packaged_flatpak_hls=flatpak_hls,real_obs_or_stream=bool(isolated_obs))
                print(json.dumps(result,indent=2,ensure_ascii=False))
            finally:
                if ui and ui.poll() is None:
                    ui.terminate()
                    try:ui.communicate(timeout=15)
                    except subprocess.TimeoutExpired:ui.kill();ui.communicate(timeout=10)
                if worker and worker.poll() is None:
                    (root/'companion-stop').touch()
                    try:worker.wait(timeout=40)
                    except subprocess.TimeoutExpired:worker.kill();worker.wait(timeout=10)
                done.set();observer.join(timeout=3);client.close()


if __name__=='__main__':main()
