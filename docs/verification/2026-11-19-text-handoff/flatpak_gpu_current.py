#!/usr/bin/env python3
"""Test an actual Flatpak UI with public RSS, local AI models and a disposable host companion."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from uuid import UUID

import httpx
from obs_deb_yue_concurrency import gpu_child

ROOT = Path('/run/media/jolanda/Work/Projekty/NewsRS')
APP_ID = 'io.github.LucasHefi.NewsRS'
FEED_URL = 'https://example.org/feed'
SEED = '''
from pathlib import Path
import json,sqlite3
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from newsrs.migrate import upgrade_database
from newsrs.db import default_database_path
from newsrs.main import app
upgrade_database(default_database_path())
from newsrs.model_catalog import REPOSITORY, REVISION, LICENSE_URL
from newsrs.rss_fetch import FeedResponse
ack_path=default_database_path().parent/'.probe-ack.json'
ack=json.loads(ack_path.read_text())
ack_path.unlink()
assert (ack['repository'],ack['revision'],ack['license_id'],ack['license_url'])==(REPOSITORY,REVISION,'cc-by-nc-4.0',LICENSE_URL)
with sqlite3.connect(default_database_path()) as db:
 db.execute('INSERT INTO model_license_acknowledgments (id,repository,revision,license_id,license_url,created_at) VALUES (?,?,?,?,?,?)',
            (str(uuid4()),*(ack[k] for k in ('repository','revision','license_id','license_url','created_at'))))
with TestClient(app) as client:
 feed=client.post('/api/v1/feeds',json={'title':'Syntetický Flatpak zdroj','url':'https://example.org/feed'})
 assert feed.status_code==201
 xml=b'<rss><channel><item><guid>flatpak-probe</guid><title>Mesto otevrelo knihovnu</title><description>Fiktivni mistni zprava.</description></item></channel></rss>'
 with patch('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml,None,None,url)):
  assert client.post('/api/v1/feeds/'+feed.json()['id']+'/refresh').status_code==200
 [article]=client.get('/api/v1/articles').json()
 assert client.post('/api/v1/articles/'+article['id']+'/decision',json={'decision':'selected','expected_revision_id':article['current_revision_id']}).status_code==200
 catalog=client.get('/api/v1/models').json()
 selected=client.post('/api/v1/models/select',json={'source':'local_studio','expected_revision':catalog['preference_revision']})
 if selected.status_code!=200: raise RuntimeError('Model selection failed: '+str(selected.status_code)+' '+selected.text[:300])
'''


def checked(path, expected):
    path = path.resolve(strict=True)
    if not re.fullmatch('[a-f0-9]{64}', expected) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise RuntimeError('Package hash mismatch')
    return path


def stop(process, *, timeout=20):
    if process is None: return True
    if process.poll() is None:
        process.terminate()
        try: process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=10); return False
    return True


def interrupt(_signum, _frame):
    raise SystemExit('Test interrupted')


def pipeline_artifact(data, result):
    """Locate only the artifact created by this disposable browser run."""
    job_id, entry_id = result.get('job_id'), result.get('playlist_entry_id')
    try:
        if not all(isinstance(value, str) and str(UUID(value)) == value for value in (job_id, entry_id)):
            raise ValueError
    except (ValueError, AttributeError, TypeError):
        raise RuntimeError('Invalid test job or playlist identity') from None
    directory = (data / 'music-artifacts').resolve(strict=True)
    artifact = directory / (job_id + '.wav')
    if artifact.is_symlink() or not artifact.is_file() or artifact.stat().st_size > 100 * 1024 * 1024:
        raise RuntimeError('Invalid test artifact')
    with artifact.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return artifact, job_id, entry_id, digest


def test_generated_backup(data, origin, result, shared, env):
    """Back up and restore only the current disposable pipeline dataset."""
    artifact, job_id, entry_id, digest = pipeline_artifact(data, result)
    article_id = result.get('article_id')
    try:
        if not isinstance(article_id, str) or str(UUID(article_id)) != article_id: raise ValueError
    except (ValueError, AttributeError):
        raise RuntimeError('Invalid disposable article identity') from None
    with httpx.Client(base_url=origin, headers={'Origin': origin}, timeout=120, trust_env=False) as client:
        started = client.post('/api/v1/backups')
        if started.status_code != 202: raise RuntimeError('Disposable backup did not start')
        backup_id = started.json().get('backup_id')
        if not isinstance(backup_id, str) or str(UUID(backup_id)) != backup_id:
            raise RuntimeError('Invalid disposable backup identity')
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            response = client.get('/api/v1/backups')
            if response.status_code != 200: raise RuntimeError('Backup status unavailable')
            status = response.json().get('status', {})
            if status.get('backup_id') == backup_id and not status.get('running'):
                if status.get('state') != 'complete': raise RuntimeError('Disposable backup failed')
                break
            time.sleep(.2)
        else: raise RuntimeError('Disposable backup timed out')
        restored = client.post(f'/api/v1/backups/{backup_id}/restore-local')
        if restored.status_code != 200: raise RuntimeError('Disposable restore failed')
        summary = restored.json(); restore_id = summary.get('restore_id')
        if not isinstance(restore_id, str) or str(UUID(restore_id)) != restore_id:
            raise RuntimeError('Invalid disposable restore identity')
        expected = data / 'restores' / restore_id
        if Path(summary.get('directory', '')) != expected or expected.is_symlink() or not expected.is_dir():
            raise RuntimeError('Unexpected disposable restore destination')
        if summary.get('artifacts') != 1: raise RuntimeError('Restored artifact count mismatch')
        code = r'''import hashlib,json,sys
from fastapi.testclient import TestClient
from newsrs.main import app
expected=json.load(sys.stdin);client=TestClient(app)
playlist=client.get('/api/v1/playlist');lyrics=client.get('/api/v1/lyrics');jobs=client.get('/api/v1/music/jobs')
if any(response.status_code!=200 for response in (playlist,lyrics,jobs)):raise RuntimeError('Restored API unavailable')
entries=playlist.json()['entries'];docs=lyrics.json();tasks=jobs.json()
if len(entries)!=1 or entries[0]['id']!=expected['entry'] or entries[0]['artifact_id']!=expected['job'] or not all(entries[0][key] for key in ('approved','source_current','lyric_current','file_present')):raise RuntimeError('Restored playlist differs')
if len(docs)!=1 or docs[0]['source']['article_id']!=expected['article'] or not docs[0]['sources_current']:raise RuntimeError('Restored source differs')
if len(tasks)!=1 or tasks[0]['id']!=expected['job'] or tasks[0]['status']!='succeeded':raise RuntimeError('Restored generation differs')
audio=client.get('/api/v1/playlist/entries/'+expected['entry']+'/audio')
if audio.status_code!=200 or hashlib.sha256(audio.content).hexdigest()!=expected['digest']:raise RuntimeError('Restored audio differs')
print(json.dumps({'restored_source_and_playlist_verified':True,'restored_audio_sha256':expected['digest']}))
'''
        command = [*shared, f'--env=NEWSRS_DATA_DIR={expected}', '--env=PYTHONPATH=/app/lib/newsrs/python',
                   '--command=python3', APP_ID, '-c', code]
        observed = subprocess.run(command, env=env, input=json.dumps({'entry':entry_id,'job':job_id,'article':article_id,'digest':digest}),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
        if observed.returncode: raise RuntimeError('Restored packaged API failed: ' + observed.stderr[-1000:])
        checked = json.loads(observed.stdout)
        original = client.get(f'/api/v1/playlist/entries/{entry_id}/audio')
        if (original.status_code != 200 or hashlib.sha256(original.content).hexdigest() != digest
                or checked.get('restored_audio_sha256') != digest):
            raise RuntimeError('Original or restored audio did not match')
        return {'created_by_running_flatpak':True,'restored_by_running_flatpak':True,
                'original_audio_preserved':True,**checked}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-public-rss-gpu',action='store_true')
    parser.add_argument('--test-isolated-obs',action='store_true',help='Use a copied test playlist in isolated OBS with a local-only receiver.')
    parser.add_argument('--test-running-flatpak-hls',action='store_true',help='Test the running disposable Flatpak audio bridge and revoke only its test article.')
    parser.add_argument('--test-direct-isolated-obs',action='store_true',help='Record the running disposable Flatpak bridge in isolated OBS.')
    parser.add_argument('--test-local-rtmp',action='store_true',help='Send a test-only stream to a private local receiver inside isolated OBS.')
    parser.add_argument('--test-newsrs-control',action='store_true',help='Control the isolated local stream via the running disposable Flatpak API.')
    parser.add_argument('--test-browser-control',action='store_true',help='Control the test stream in a disposable browser instead of directly using the API.')
    parser.add_argument('--test-backup-restore',action='store_true',help='Back up and restore this disposable generated playlist.')
    parser.add_argument('--bundle',type=Path,required=True);parser.add_argument('--bundle-sha256',required=True)
    parser.add_argument('--deb',type=Path,required=True);parser.add_argument('--deb-sha256',required=True)
    parser.add_argument('--chromium',type=Path,required=True)
    parser.add_argument('--ollama-install',type=Path,required=True);parser.add_argument('--ollama-models',type=Path,required=True)
    parser.add_argument('--text-model',required=True)
    args=parser.parse_args()
    if not args.run_public_rss_gpu:parser.error('Explicit --run-public-rss-gpu is required.')
    if args.test_direct_isolated_obs and not args.test_running_flatpak_hls:
        parser.error('Direct OBS requires --test-running-flatpak-hls.')
    if args.test_local_rtmp and not args.test_direct_isolated_obs:
        parser.error('Local RTMP requires --test-direct-isolated-obs.')
    if args.test_newsrs_control and not args.test_local_rtmp:
        parser.error('NewsRS control requires --test-local-rtmp.')
    if args.test_browser_control and not args.test_newsrs_control:
        parser.error('Browser control requires --test-newsrs-control.')
    bundle=checked(args.bundle,args.bundle_sha256);deb=checked(args.deb,args.deb_sha256)
    chromium=args.chromium.resolve(strict=True);install=args.ollama_install.resolve(strict=True);models=args.ollama_models.resolve(strict=True)
    if not chromium.is_file() or not (install/'bin/ollama').is_file() or not models.is_dir():
        parser.error('Required browser or local model files are missing.')
    sys.path.insert(0,str(ROOT/'backend'))
    from newsrs.music_runtime import local_recording_studio_runtime, studio_engine_dir
    from newsrs.music_watch_status import observe
    runtime=local_recording_studio_runtime()
    studio_engine=studio_engine_dir()
    if runtime is None or not (studio_engine/'yue-synth').is_file():raise RuntimeError('The required local YuE2 runtime is unavailable.')
    old_handler=signal.signal(signal.SIGTERM,interrupt)
    try:
      with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-real-ui-') as temporary:
        root=Path(temporary)
        home,xdg_data,config,cache,xdg_runtime,installation,extracted,commands,data,appui,companionui=(root/n for n in
            ('home','xdg-data','config','cache','runtime','installation','deb','bin','data','app-ui','worker-ui'))
        for path in (home,xdg_data,config,cache,xdg_runtime,installation,extracted,commands,data,appui,companionui):path.mkdir(mode=0o700)
        acknowledgment_path=data/'.probe-ack.json'
        acknowledgment_path.write_bytes(Path(os.environ['NEWSRS_TEST_MODEL_ACK']).read_bytes())
        acknowledgment_path.chmod(0o600)
        env={'HOME':str(home),'XDG_DATA_HOME':str(xdg_data),'XDG_CONFIG_HOME':str(config),'XDG_CACHE_HOME':str(cache),
             'XDG_RUNTIME_DIR':str(xdg_runtime),'FLATPAK_USER_DIR':str(installation),
             'DBUS_SESSION_BUS_ADDRESS':'unix:path=/nonexistent','PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related','--no-deps','--assumeyes',str(bundle)],
                       env=env,stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=90)
        location=subprocess.run(['flatpak','info','--user','--show-location',APP_ID,'prototype'],env=env,capture_output=True,text=True,check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(installation.resolve()):raise RuntimeError('Unexpected Flatpak installation location')
        subprocess.run(['dpkg-deb','--extract',str(deb),str(extracted)],check=True,timeout=30)
        (commands/'zenity').write_text('''#!/bin/sh
case "$1" in
 --question) exit 0;;
 --info) : > "$TEST_DIR/ready"; while [ ! -e "$TEST_DIR/stop" ]; do /bin/sleep 0.05; done; exit 0;;
 --error) printf "%s" "$*" > "$TEST_DIR/error"; exit 0;;
 *) exit 1;;
esac
''')
        (commands/'xdg-open').write_text('#!/bin/sh\nprintf "%s" "$1" > "$TEST_DIR/url"\n')
        for path in commands.iterdir():path.chmod(0o755)
        shared=['flatpak','run','--user','--branch=prototype','--sandbox','--no-session-bus',
                '--share=network','--nodevice=all',f'--filesystem={root}:rw',
                f'--filesystem={studio_engine}:ro',f'--filesystem={runtime.model.parent}:ro',
                f'--env=HOME={Path.home()}',f'--env=NEWSRS_DATA_DIR={data}',
                '--env=PYTHONDONTWRITEBYTECODE=1',f'--env=PATH={commands}:/app/bin:/usr/bin:/bin']
        seeded=subprocess.run([*shared,'--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3',APP_ID,'-c',SEED],
                              env=env,capture_output=True,text=True,timeout=60)
        if seeded.returncode:
            raise RuntimeError('Test setup failed: '+seeded.stderr[-2000:])
        with socket.socket() as reserve:
            reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
        model_url=f'http://127.0.0.1:{port}'
        ollama_cmd=['bwrap','--die-with-parent','--unshare-all','--share-net','--new-session',
          '--ro-bind','/usr','/usr','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
          '--symlink','usr/bin','/bin','--proc','/proc','--dev','/dev','--tmpfs','/tmp','--dir','/opt',
          '--ro-bind',str(install),'/opt/ollama','--ro-bind',str(models),'/models','--clearenv',
          '--setenv','HOME','/tmp','--setenv','PATH','/usr/bin:/bin','--setenv','OLLAMA_HOST',f'127.0.0.1:{port}',
          '--setenv','OLLAMA_MODELS','/models','--setenv','OLLAMA_NO_CLOUD','1','--setenv','CUDA_VISIBLE_DEVICES','-1',
          '/opt/ollama/bin/ollama','serve']
        llm=companion=application=browser=None
        samples=[];complete=False;clean_app=clean_companion=clean_llm=False;obs_result=None;hls_result=None;backup_result=None
        try:
            llm=subprocess.Popen(ollama_cmd,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            for _ in range(200):
                if llm.poll() is not None:raise RuntimeError('Local text service exited')
                try:
                    with httpx.Client(timeout=1,trust_env=False) as client:
                        response=client.get(model_url+'/api/tags')
                        if response.status_code==200:
                            if args.text_model not in [item['name'] for item in response.json()['models']]:raise RuntimeError('Text model not found')
                            break
                except httpx.HTTPError:time.sleep(.1)
            else:raise RuntimeError('Local text service timed out')
            worker_env={'HOME':str(Path.home()),'PATH':f'{commands}:/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8',
                        'TEST_DIR':str(companionui),'PYTHONDONTWRITEBYTECODE':'1'}
            companion=subprocess.Popen([str(extracted/'usr/bin/newsrs-prototype'),'flatpak-worker','--data-dir',str(data)],
                env=worker_env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
            for _ in range(200):
                if companion.poll() is not None:raise RuntimeError('Test companion exited')
                if (companionui/'ready').exists() and observe(data)['state']=='recent':break
                time.sleep(.05)
            else:raise RuntimeError('Test companion did not become ready')
            app_cmd=[*shared,f'--env=TEST_DIR={appui}',APP_ID]
            application=subprocess.Popen(app_cmd,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL,start_new_session=True)
            for _ in range(600):
                if application.poll() is not None:raise RuntimeError('Test Flatpak exited')
                if (appui/'error').exists():raise RuntimeError('Test Flatpak reported a startup error')
                if (appui/'ready').exists() and (appui/'url').exists():break
                time.sleep(.05)
            else:raise RuntimeError('Test Flatpak did not become ready')
            origin=(appui/'url').read_text().strip()
            if not re.fullmatch(r'http://127\.0\.0\.1:\d{1,5}',origin):raise RuntimeError('Unexpected Flatpak origin')
            node_env=os.environ.copy();node_env['NODE_PATH']=node_env.get('NODE_PATH','')
            with tempfile.TemporaryFile(mode='w+t') as output, tempfile.TemporaryFile(mode='w+t') as errors:
                browser=subprocess.Popen(['node','/run/media/jolanda/Work/Projekty/NewsRS/docs/verification/2026-11-19-text-handoff/flatpak-gpu-browser.cjs'],
                    env=node_env,stdin=subprocess.PIPE,stdout=output,stderr=errors,text=True)
                browser.stdin.write(json.dumps({'origin':origin,'model_endpoint':model_url,'text_model':args.text_model,
                                               'feed_url':FEED_URL,'chromium':str(chromium)}));browser.stdin.close();browser.stdin=None
                deadline=time.monotonic()+360
                while browser.poll() is None and time.monotonic()<deadline:
                    if application.poll() is not None or companion.poll() is not None or llm.poll() is not None:
                        raise RuntimeError('A test process stopped early')
                    pid=gpu_child(companion.pid)
                    if pid is not None:
                        try:
                            reading=subprocess.run(['nvidia-smi','--query-compute-apps=pid,used_gpu_memory','--format=csv,noheader,nounits'],
                                                   stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=2)
                            if reading.returncode==0:
                                for row in reading.stdout.splitlines():
                                    fields=[x.strip() for x in row.split(',')]
                                    if len(fields)==2 and fields[0]==str(pid) and fields[1].isdigit():samples.append(int(fields[1]))
                        except (OSError,subprocess.SubprocessError):pass
                    time.sleep(.25)
                if browser.poll() is None:raise RuntimeError('Browser test timed out')
                output.seek(0);errors.seek(0)
                if browser.returncode:raise RuntimeError('Browser test failed: '+errors.read()[-1500:])
                result=json.load(output)
                if not result.get('ok') or not samples:raise RuntimeError('Browser or owned GPU observation failed')
                if args.test_isolated_obs:
                    from rss_music_pipeline import test_isolated_obs
                    artifact,job_id,entry_id,digest=pipeline_artifact(data,result)
                    obs_result=test_isolated_obs(data,artifact,job_id,entry_id,digest)
                if args.test_backup_restore:
                    backup_result=test_generated_backup(data,origin,result,shared,env)
                if args.test_running_flatpak_hls:
                    from flatpak_acestep_browser import test_generated_audio_in_flatpak_hls
                    artifact, job_id, entry_id, digest = pipeline_artifact(data, result)
                    article_id=result.get('article_id')
                    try:
                        if not isinstance(article_id,str) or str(UUID(article_id)) != article_id: raise ValueError
                    except (ValueError, AttributeError):
                        raise RuntimeError('Invalid disposable article identity') from None
                    base=[*shared,'--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3',APP_ID,'-c']
                    callback = None
                    if args.test_direct_isolated_obs:
                        from isolated_obs_hls_relay import run_obs
                        callback = lambda port, segment, artifact: run_obs(port, segment, artifact, local_stream=args.test_local_rtmp,
                                                                          control_origin=origin if args.test_newsrs_control else None,
                                                                          browser_path=chromium if args.test_browser_control else None)
                    with httpx.Client(base_url=origin,headers={'Origin':origin},timeout=60,trust_env=False) as client:
                        hls_result=test_generated_audio_in_flatpak_hls(data,client,result,origin,article_id,base,env,callback)
                    if hls_result['source_audio_sha256'] != digest:
                        raise RuntimeError('Live bridge source differs from browser artifact')
                complete=True
        finally:
            if browser is not None and browser.poll() is None:stop(browser)
            (appui/'stop').touch();(companionui/'stop').touch()
            if application is not None:
                try:application.wait(timeout=45);clean_app=application.returncode==0
                except subprocess.TimeoutExpired:stop(application);clean_app=False
            if companion is not None:
                try:companion.wait(timeout=45);clean_companion=companion.returncode==0 and observe(data)['state']=='offline'
                except subprocess.TimeoutExpired:stop(companion);clean_companion=False
            clean_llm=stop(llm)
        if not complete or not all((clean_app,clean_companion,clean_llm)):
            raise RuntimeError('Test processes did not all stop cleanly')
        print(json.dumps({'ok':True,'bundle_sha256':args.bundle_sha256,'deb_sha256':args.deb_sha256,
            'flatpak_normal_launcher':True,'disposable_installation':True,'test_dialogs_and_browser_open_simulated':True,
            'host_companion_from_deb':True,'gpu_samples':len(samples),'gpu_memory_max_mib':max(samples),
            'flatpak_and_companion_stopped':True,'local_text_service_stopped':True,'browser':result,
            'isolated_obs':obs_result,'running_flatpak_hls':hls_result,'backup_restore':backup_result},ensure_ascii=False))
      return 0
    finally:
      signal.signal(signal.SIGTERM,old_handler)


if __name__=='__main__':sys.exit(main())
