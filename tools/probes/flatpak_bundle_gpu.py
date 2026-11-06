#!/usr/bin/env python3
"""Test packaged Flatpak API -> separate DEB worker -> local GPU with synthetic data.

Runs no OBS and opens no physical audio device. A fake model-license
acknowledgement exists only in the disposable test database.
"""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import shutil
import subprocess
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4
import wave
from threading import Event

import httpx

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from flatpak_host_worker_smoke import ENQUEUE, READ, STATUS

AGENT_ENQUEUE = r'''
import json, os, secrets, sys
from fastapi.testclient import TestClient
from newsrs.main import app as ordinary
from newsrs.agent_audio_api import app
token = secrets.token_urlsafe(32)
os.environ['NEWSRS_AGENT_JOBS_WRITE_TOKEN'] = token
status = TestClient(ordinary).get('/api/v1/music/runtime').json().get('external_worker')
if not status or status.get('state') != 'recent':
    print(json.dumps({'ok':False,'reason':'watcher_not_recent'})); sys.exit(1)
client = TestClient(app, base_url='http://127.0.0.1:18766', client=('127.0.0.1',1234))
payload = json.loads(sys.argv[1])
headers = {'Authorization':'Bearer '+token}
first = client.post('/api/v1/jobs',headers=headers,json=payload)
if first.status_code != 200:
    print(json.dumps({'ok':False,'http_status':first.status_code}));sys.exit(1)
body = first.json()
again = client.post('/api/v1/jobs',headers=headers,json=payload)
if not body['created'] or body['worker_started'] or body['worker_mode'] != 'external' or again.status_code != 200 or again.json()['created'] or again.json()['job_id'] != body['job_id']:
    print(json.dumps({'ok':False,'reason':'replay_or_queue_failed'}));sys.exit(1)
print(json.dumps({'ok':True,'job_id':body['job_id'],'worker_started':False,'watcher':status['state']}))
'''

AGENT_REVIEW = r'''
import asyncio, hashlib, json, os, secrets, select, subprocess, sys, time
from mcp import Client
from mcp.client.stdio import StdioServerParameters
job_id=sys.argv[1]
tokens={name:secrets.token_urlsafe(32) for name in ('TRACKS','TRACK_AUDIO','TRACKS_WRITE','PLAYLIST','PLAYLIST_WRITE')}
env=os.environ.copy();env.update({'NEWSRS_AGENT_'+name+'_TOKEN':value for name,value in tokens.items()})
env.pop('NEWSRS_AGENT_AUDIO_PORT',None);env.pop('NEWSRS_AGENT_SOCKET',None)
service=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--unix'],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
try:
 if not select.select([service.stdout],[],[],15)[0]:raise RuntimeError('agent socket unavailable')
 path=service.stdout.readline().strip()
 if not path.startswith('/'):raise RuntimeError('bad agent socket')
 env['NEWSRS_AGENT_SOCKET']=path
 async def run():
  params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],env=env)
  async with Client(params) as client:
   context=await client.call_tool('get_track_decision_context',{'artifact_id':job_id})
   if context.is_error:raise RuntimeError('track context failed')
   ctx=context.structured_content
   if ctx['status']!='draft' or ctx['sequence']!=0 or not ctx['source_current'] or not ctx['lyric_current']:raise RuntimeError('unexpected track status')
   digest=hashlib.sha256();offset=0;chunks=0
   import base64
   while offset is not None:
    part=await client.call_tool('track_audio_read_chunk',{'artifact_id':job_id,'offset':offset,'expected_sha256':ctx['sha256']})
    if part.is_error:raise RuntimeError('track audio failed')
    value=part.structured_content
    digest.update(base64.b64decode(value['base64'],validate=True));offset=value['next_offset'];chunks+=1
   if digest.hexdigest()!=ctx['sha256'] or chunks<2:raise RuntimeError('track audio mismatch')
   decision={'artifact_id':job_id,'decision':'approved','expected_sequence':0,'expected_sha256':ctx['sha256']}
   result=await client.call_tool('decide_track',decision)
   if result.is_error or result.structured_content['decision']!='approved':raise RuntimeError('track decision failed')
   if not (await client.call_tool('decide_track',decision)).is_error:raise RuntimeError('stale decision accepted')
   playlist=await client.call_tool('playlist_list',{})
   if playlist.is_error:raise RuntimeError('playlist read failed')
   added=await client.call_tool('playlist_add',{'artifact_id':job_id,'expected_revision':playlist.structured_content['revision']})
   if added.is_error or not added.structured_content['changed']:raise RuntimeError('playlist add failed')
   current=await client.call_tool('playlist_list',{})
   if current.is_error or not any(entry['artifact_id']==job_id for entry in current.structured_content['entries']):raise RuntimeError('playlist did not contain track')
   return {'ok':True,'mcp_read_chunks':chunks,'audio_sha256':digest.hexdigest(),'agent_approved':True,'playlist_added':True}
 result=asyncio.run(run())
finally:
 service.terminate()
 out,err=service.communicate(timeout=15)
 if any(token in out+err for token in tokens.values()):raise RuntimeError('test token exposed')
print(json.dumps(result))
'''
from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.model_catalog import FILES, MODEL_IDS, LICENSE_URL, REPOSITORY, REVISION
from newsrs.model_downloads import download_one, managed_directory_fd
from newsrs.models import ModelLicenseAcknowledgment
from newsrs.music_runtime import selected_runtime
from newsrs.music_watch_status import observe
from newsrs.music_watch_gpu import observe_gpu
from newsrs.system_metrics import read_gpus
from newsrs.rss_fetch import FeedResponse


APP_ID = 'io.github.LucasHefi.NewsRS'


def terminate_with_cleanup(signum, frame):
    # The parent concurrency probe may stop us; unwind our finally blocks so
    # that the separately sessioned companion and disposable data are cleaned.
    raise SystemExit(128 + signum)


RECOVERY_CLIENT = r'''
import json, os, sys, time
from pathlib import Path
from fastapi.testclient import TestClient
from newsrs.main import app

job_id=sys.argv[1]
with TestClient(app) as client:
    (Path(os.environ['NEWSRS_DATA_DIR'])/'.recovery-client-ready').touch()
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        response=client.get('/api/v1/music/jobs')
        if response.status_code != 200:
            raise RuntimeError('API unavailable during recovery')
        job=next(item for item in response.json() if item['id']==job_id)
        if job['status']=='interrupted':
            tracks=client.get('/api/v1/tracks')
            if tracks.status_code != 200 or any(item['id']==job_id for item in tracks.json()):
                raise RuntimeError('Interrupted job unexpectedly published a track')
            status=client.get('/api/v1/music/runtime').json()['external_worker']
            print(json.dumps({'job_status':job['status'],'result_id':job['result_id'],
                              'failure_code':job['failure_code'],'watcher_state':status['state'],
                              'track_published':False}),flush=True)
            break
        if job['status'] in ('failed','succeeded','cancelled'):
            raise RuntimeError('Unexpected terminal status: '+job['status'])
        time.sleep(.5)
    else:
        raise RuntimeError('Recovery timed out')
'''

GPU_METRICS = r'''
import json
from fastapi.testclient import TestClient
from newsrs.main import app
client=TestClient(app)
response=client.get('/api/v1/system/metrics')
if response.status_code != 200:
 raise RuntimeError('Metrics API unavailable')
print(json.dumps(response.json()['gpu'],ensure_ascii=False))
'''

GPU_UI_SERVER = r'''
import json,socket,sys,threading,time
from pathlib import Path
import uvicorn
from newsrs.local_ui import mount_web
from newsrs.main import app
listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(64)
origin='http://127.0.0.1:'+str(listener.getsockname()[1])
app.state.desktop_origin=origin
mount_web(app,Path('/app/share/newsrs/web'))
server=uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False,lifespan='off'))
thread=threading.Thread(target=lambda:server.run(sockets=[listener]),daemon=True);thread.start()
try:
 deadline=time.monotonic()+30
 while not server.started:
  if not thread.is_alive() or time.monotonic()>deadline:raise RuntimeError('UI server did not start')
  time.sleep(.05)
 print(json.dumps({'origin':origin}),flush=True)
 if not sys.stdin.readline():raise RuntimeError('UI test did not finish')
finally:
 server.should_exit=True;thread.join(timeout=15);listener.close()
 if thread.is_alive():raise RuntimeError('UI server did not stop')
'''

RETRY_ENQUEUE = r'''
import json, sys
from fastapi.testclient import TestClient
from newsrs.main import app

client=TestClient(app)
parent_id,key=sys.argv[1:]
response=client.post('/api/v1/music/jobs/'+parent_id+'/retry',json={'request_key':key})
if response.status_code != 200:
    raise RuntimeError('Retry was refused: '+str(response.status_code))
result=response.json()
if not result['created'] or result['worker_started'] or result['worker_mode']!='external':
    raise RuntimeError('Retry did not remain in the external queue')
print(json.dumps(result),flush=True)
'''

CANCEL_JOB = r'''
import json, sys
from fastapi.testclient import TestClient
from newsrs.main import app
with TestClient(app) as client:
    response=client.post('/api/v1/music/jobs/'+sys.argv[1]+'/cancel')
    if response.status_code != 200:
        raise RuntimeError('Cancellation was refused: '+str(response.status_code))
    print(json.dumps({'status':response.json()['status']}),flush=True)
'''

REJECTED_READ = r'''
import json, sys
from fastapi.testclient import TestClient
from newsrs.main import app

job_id=sys.argv[1]
with TestClient(app) as client:
    jobs=client.get('/api/v1/music/jobs')
    tracks=client.get('/api/v1/tracks')
    if jobs.status_code != 200 or tracks.status_code != 200:
        raise RuntimeError('Flatpak API unavailable')
    job=next(item for item in jobs.json() if item['id']==job_id)
    print(json.dumps({'status':job['status'], 'failure_code':job['failure_code'],
                      'result_id':job['result_id'],
                      'track_published':any(item['id']==job_id for item in tracks.json())}))
'''


def engine_descendant(root_pid: int) -> int | None:
    """Find only a yue-synth process descended from the process started by this probe."""
    records = {}
    for path in Path('/proc').iterdir():
        if not path.name.isdigit():
            continue
        try:
            raw = (path / 'stat').read_text()
            end = raw.rfind(')')
            parent = int(raw[end + 2:].split()[1])
            records[int(path.name)] = (raw[raw.find('(') + 1:end], parent)
        except (OSError, ValueError, IndexError):
            continue
    for pid, (name, parent) in records.items():
        if name != 'yue-synth':
            continue
        seen = {pid}
        while parent not in seen and parent in records:
            if parent == root_pid:
                return pid
            seen.add(parent)
            parent = records[parent][1]
    return None


def music_worker_ancestor(engine_pid: int, launcher_pid: int) -> tuple[int, int] | None:
    """Find the owned daemon and its watcher between an engine and test launcher."""
    current = engine_pid
    worker = watcher = None
    for _ in range(50):
        try:
            proc = Path('/proc') / str(current)
            raw = (proc / 'stat').read_text()
            parent = int(raw[raw.rfind(')') + 2:].split()[1])
            args = (proc / 'cmdline').read_bytes().split(b'\0')
            if b'newsrs.music_daemon' in args: worker = current
            if b'newsrs.music_watch' in args: watcher = current
            if parent == launcher_pid:
                return (worker, watcher) if worker is not None and watcher is not None else None
            if parent <= 1 or parent == current:
                return None
            current = parent
        except (OSError, ValueError, IndexError):
            return None
    return None


def checked_file(path: Path, digest: str) -> Path:
    path = path.resolve(strict=True)
    if not re.fullmatch('[a-f0-9]{64}', digest) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError('Nesouhlasí kontrolní součet balíčku.')
    return path


def owned_gpu_memory_reported_mb(pid: int) -> int | None:
    """Return GPU-0 memory only for our verified descendant; never report other processes."""
    try:
        result = subprocess.run(['nvidia-smi', 'pmon', '-i', '0', '-c', '1', '-s', 'm'],
                                capture_output=True, text=True, timeout=5, check=True)
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) >= 4 and fields[0] == '0' and fields[1] == str(pid) and fields[3].isdecimal():
                return int(fields[3])
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    signal.signal(signal.SIGTERM, terminate_with_cleanup)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--bundle-sha256', required=True)
    parser.add_argument('--deb', type=Path, required=True)
    parser.add_argument('--deb-sha256', required=True)
    parser.add_argument('--run-synthetic-gpu', action='store_true')
    parser.add_argument('--agent-enqueue', action='store_true', help='Queue through the packaged scoped agent API.')
    parser.add_argument('--agent-review', action='store_true', help='Review the generated track and add it to the test playlist through MCP.')
    parser.add_argument('--model', choices=tuple(MODEL_IDS), default='yue2-3b-q8_0')
    parser.add_argument('--download-variant-to-test-data', action='store_true',
                        help='Download the chosen non-Q8 weights into disposable test data.')
    parser.add_argument('--measure-own-gpu-memory', action='store_true',
                        help='Sample GPU memory only for the test-owned engine process.')
    parser.add_argument('--long-run', action='store_true',
                        help='Use a longer synthetic task for concurrent integration measurements.')
    parser.add_argument('--prevent-early-end', action='store_true', help='Exercise the experimental semantic minimum.')
    parser.add_argument('--verify-gpu-telemetry', action='store_true',
                        help='Verify fresh host GPU readings in the packaged Flatpak before, during and after the watcher.')
    parser.add_argument('--verify-gpu-ui', action='store_true', help='Also check packaged UI with a local browser.')
    parser.add_argument('--verify-music-ui', action='store_true', help='Queue and approve the synthetic song through the packaged UI.')
    parser.add_argument('--chromium', type=Path, help='Local Chromium executable for --verify-gpu-ui.')
    parser.add_argument('--kill-companion-during-generation', action='store_true',
                        help='Prove cleanup after killing only this probe’s own companion process.')
    parser.add_argument('--kill-watcher-instead', action='store_true',
                        help='Kill the owned watcher itself instead of its launcher during the crash test.')
    parser.add_argument('--verify-recovery-ui', action='store_true', help='Retry the interrupted task through the packaged browser UI.')
    parser.add_argument('--retry-after-recovery', action='store_true',
                        help='After crash recovery, explicitly retry with the real local GPU.')
    parser.add_argument('--reject-source-during-generation', action='store_true',
                        help='Reject only the synthetic source while the owned engine is running.')
    parser.add_argument('--reselect-rejected-source', action='store_true',
                        help='Immediately select the synthetic source again after rejecting it.')
    parser.add_argument('--cancel-during-generation', action='store_true',
                        help='Cancel the synthetic job through the packaged Flatpak API.')
    args = parser.parse_args()
    if args.reselect_rejected_source and not args.reject_source_during_generation:
        parser.error('Reselection requires --reject-source-during-generation.')
    if not args.run_synthetic_gpu:
        parser.error('Explicitní --run-synthetic-gpu je nutný pro spuštění modelu na GPU.')
    if (args.model != 'yue2-3b-q8_0') != args.download_variant_to_test_data:
        parser.error('Non-Q8 test requires --download-variant-to-test-data; it is not used for Q8.')
    if args.retry_after_recovery and not args.kill_companion_during_generation:
        parser.error('Opakování vyžaduje zkoušku pádu --kill-companion-during-generation.')
    if args.verify_recovery_ui and (not args.retry_after_recovery or args.chromium is None or not args.chromium.is_absolute()):
        parser.error('Recovery UI needs --retry-after-recovery and an absolute --chromium path.')
    if args.kill_watcher_instead and not args.kill_companion_during_generation:
        parser.error('Pád dohledu vyžaduje zkoušku pádu.')
    if args.reject_source_during_generation and (args.kill_companion_during_generation or not args.long_run):
        parser.error('Změna zdroje vyžaduje --long-run a nelze ji spojit se zkouškou pádu.')
    if args.cancel_during_generation and (not args.long_run or args.kill_companion_during_generation or args.reject_source_during_generation):
        parser.error('Storno vyžaduje --long-run bez zkoušky pádu nebo změny zdroje.')
    if args.verify_gpu_telemetry and (not args.long_run or args.kill_companion_during_generation or args.reject_source_during_generation or args.cancel_during_generation):
        parser.error('Ověření metrik vyžaduje --long-run bez zkoušky pádu nebo změny zdroje.')
    if args.verify_gpu_ui and (not args.verify_gpu_telemetry or args.chromium is None or not args.chromium.is_absolute()):
        parser.error('Ověření UI vyžaduje --verify-gpu-telemetry a absolutní cestu --chromium.')
    if args.verify_music_ui and (args.chromium is None or not args.chromium.is_absolute() or args.model != 'yue2-3b-q8_0' or args.long_run or args.kill_companion_during_generation or args.reject_source_during_generation or args.cancel_during_generation or args.verify_gpu_ui):
        parser.error('Hudební UI test vyžaduje Chromium, výchozí model a běžný krátký běh bez ostatních UI/failure zkoušek.')
    if args.agent_enqueue and args.verify_music_ui:
        parser.error('Agent queue and UI queue are separate tests.')
    if args.agent_review and (not args.agent_enqueue or args.kill_companion_during_generation or args.cancel_during_generation or args.reject_source_during_generation):
        parser.error('Agent review requires a successful agent-enqueue scenario.')
    bundle = checked_file(args.bundle, args.bundle_sha256)
    deb = checked_file(args.deb, args.deb_sha256)
    real_home = Path.home()
    start = time.monotonic()

    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-bundle-gpu-') as temporary:
        root = Path(temporary)
        test_data, home, xdg_data, config, cache, xdg_runtime, installation, extracted, commands = (
            root / name for name in ('data', 'home', 'xdg-data', 'config', 'cache', 'runtime', 'installation', 'deb', 'bin'))
        for path in (test_data, home, xdg_data, config, cache, xdg_runtime, installation, extracted, commands):
            path.mkdir(mode=0o700)
        flatpak_env = {'HOME': str(home), 'XDG_DATA_HOME': str(xdg_data), 'XDG_CONFIG_HOME': str(config),
                       'XDG_CACHE_HOME': str(cache), 'XDG_RUNTIME_DIR': str(xdg_runtime),
                       'FLATPAK_USER_DIR': str(installation), 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent',
                       'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
        subprocess.run(['flatpak', 'install', '--user', '--bundle', '--noninteractive', '--no-related',
                        '--no-deps', '--assumeyes', str(bundle)], env=flatpak_env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=90)
        location = subprocess.run(['flatpak', 'info', '--user', '--show-location', APP_ID, 'prototype'],
                                  env=flatpak_env, capture_output=True, text=True, check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(installation.resolve()):
            raise RuntimeError('Instalace není v dočasném adresáři.')
        subprocess.run(['dpkg-deb', '--extract', str(deb), str(extracted)], check=True)
        desktop = extracted / 'usr/share/applications/newsrs-flatpak-worker.desktop'
        subprocess.run(['desktop-file-validate', str(desktop)], check=True)
        assert 'Exec=/usr/bin/newsrs-prototype flatpak-worker' in desktop.read_text()
        zenity = commands / 'zenity'
        zenity.write_text('''#!/bin/sh
case "$1" in
 --info) : > "$TEST_DIR/companion-ready"; while [ ! -e "$TEST_DIR/companion-stop" ]; do /bin/sleep 0.05; done;;
 --error) printf "%s" "$*" > "$TEST_DIR/companion-error";;
esac
''')
        zenity.chmod(0o755)

        with patch.dict(os.environ, {'NEWSRS_DATA_DIR': str(test_data)}):
            database = test_data / 'newsrs.sqlite3'
            upgrade_database(database)
            client = TestClient(app)
            feed = client.post('/api/v1/feeds', json={'title': 'Testovací zdroj', 'url': 'https://example.org/feed'}).json()
            xml = b'<rss><channel><item><guid>flatpak-bundle-gpu</guid><title>Fiktivni zprava</title></item></channel></rss>'
            with patch('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml, None, None, url)):
                assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
            article = client.get('/api/v1/articles').json()[0]
            assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}).status_code == 200
            lyric = client.post('/api/v1/lyrics', json={'article_id': article['id'],
                'article_revision_id': article['current_revision_id'], 'title': 'Zkušební píseň',
                'body': '[verse]\nTohle je zkušební písnička.\nDnes si jenom zpíváme.\n'}).json()
            lyric = client.post(f"/api/v1/lyrics/{lyric['id']}/approval",
                                json={'expected_revision_id': lyric['current']['id']}).json()
            engine = create_sqlite_engine(database)
            watcher = None
            recovery_client = None
            music_ui = None
            music_browser = None
            summary = None
            try:
                with Session(engine) as session:
                    session.add(ModelLicenseAcknowledgment(repository=REPOSITORY, revision=REVISION,
                                license_id='cc-by-nc-4.0', license_url=LICENSE_URL))
                    session.commit()
                if args.download_variant_to_test_data:
                    directory_fd = managed_directory_fd()
                    try:
                        filesystem = os.fstatvfs(directory_fd)
                        required = MODEL_IDS[args.model].size + FILES[1].size + 128 * 1024 * 1024
                        if filesystem.f_bavail * filesystem.f_frsize < required:
                            raise RuntimeError('V dočasném prostoru není dost místa na variantu a rezervu.')
                        local_vae = real_home / '.local/share/localhost-recording-studio/models/yue2-3b/gguf' / FILES[1].name
                        managed_vae = test_data/'models'/'yue2-gguf'/REVISION/FILES[1].name
                        shutil.copyfile(local_vae, managed_vae); managed_vae.chmod(0o600)
                        if file_sha256(managed_vae) != FILES[1].sha256:
                            raise RuntimeError('Testovací VAE neodpovídá připnutému součtu.')
                        with httpx.Client(follow_redirects=False, timeout=httpx.Timeout(30, connect=10)) as http:
                            download_one(http, directory_fd, MODEL_IDS[args.model], Event(), lambda *_: None)
                    finally:
                        os.close(directory_fd)
                    chosen = client.post('/api/v1/models/select', json={'source':'managed', 'model':args.model, 'expected_revision':0})
                    if chosen.status_code != 200:
                        raise RuntimeError('Zkušební zdroj modelu nelze vybrat.')
                runtime = selected_runtime(args.model)
                if runtime is None or runtime.model.parent != runtime.vae.parent:
                    raise RuntimeError('Známý lokální engine a model nejsou dostupné.')
                base = ['flatpak', 'run', '--user', '--branch=prototype', '--sandbox', '--no-session-bus',
                        '--unshare=network', '--nodevice=all', f'--filesystem={test_data}:rw',
                        f'--filesystem={runtime.engine_dir}:ro', f'--filesystem={runtime.model.parent}:ro',
                        f'--env=HOME={real_home}', '--env=PYTHONDONTWRITEBYTECODE=1',
                        '--env=NEWSRS_MUSIC_WORKER_MODE=external', f'--env=NEWSRS_DATA_DIR={test_data}',
                        '--env=PYTHONPATH=/app/lib/newsrs/python', '--command=python3', APP_ID, '-c']
                worker_env = {'HOME': str(real_home), 'PATH': f'{commands}:/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8',
                              'TEST_DIR': str(root),
                              'PYTHONDONTWRITEBYTECODE': '1'}
                watcher = subprocess.Popen([str(extracted / 'usr/bin/newsrs-prototype'), 'flatpak-worker',
                                            '--data-dir', str(test_data)], env=worker_env, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                for _ in range(100):
                    if watcher.poll() is not None:
                        raise RuntimeError('Externí dohled nelze spustit.')
                    if observe(test_data)['state'] == 'recent' and (root / 'companion-ready').exists():
                        break
                    time.sleep(0.05)
                else:
                    raise RuntimeError('Externí dohled neoznámil stav.')
                host_gpu = read_gpus() if args.verify_gpu_telemetry else None
                if args.verify_gpu_telemetry and not host_gpu:
                    raise RuntimeError('Hostitelské GPU pro test není dostupné.')
                def read_flatpak_gpu():
                    result = subprocess.run([*base, GPU_METRICS], env=flatpak_env, stdin=subprocess.DEVNULL,
                                            capture_output=True, text=True, timeout=25, check=True)
                    return json.loads(result.stdout)
                def valid_gpu(value):
                    return (value.get('source') == 'samostatný hudební dohled · nvidia-smi'
                            and isinstance(value.get('observed_at'), str)
                            and isinstance(value.get('devices'), list)
                            and [(x['index'],x['name']) for x in value['devices']] == [(x['index'],x['name']) for x in host_gpu])
                if args.verify_gpu_telemetry:
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline and observe_gpu(test_data) is None:
                        time.sleep(.1)
                    initial_gpu = read_flatpak_gpu()
                    if not valid_gpu(initial_gpu):
                        raise RuntimeError('Flatpak nezískal čerstvý GPU údaj od hudebního dohledu.')
                request = {'request_key': str(uuid4()), 'lyric_document_id': lyric['id'],
                           'lyric_revision_id': lyric['current']['id'], 'style': 'Czech language, melodic pop',
                           'duration_seconds': 45 if args.long_run else 10,
                           'steps': 64 if args.long_run else 8, 'seed': 42}
                if args.prevent_early_end:
                    request['prevent_early_end'] = True
                if args.model != 'yue2-3b-q8_0':
                    request['model'] = args.model
                if args.verify_music_ui:
                    ui_base = [arg for arg in base if arg != '--unshare=network']
                    ui_base.insert(ui_base.index('--nodevice=all'), '--share=network')
                    music_ui = subprocess.Popen([*ui_base, GPU_UI_SERVER], env=flatpak_env, stdin=subprocess.PIPE,
                                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
                    ready, _, _ = select.select([music_ui.stdout], [], [], 40)
                    if not ready: raise RuntimeError('Zkušební hudební UI se nespustilo.')
                    line = music_ui.stdout.readline()
                    if not line: raise RuntimeError('Zkušební hudební UI skončilo: ' + music_ui.stderr.read()[-2000:])
                    config = json.loads(line)
                    config.update({'chromium':str(args.chromium.resolve(strict=True)), 'lyric_id':lyric['id']})
                    music_browser = subprocess.Popen(['node',str(Path(__file__).with_name('flatpak_music_gpu_browser.cjs')),
                                                      json.dumps(config)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                     stderr=subprocess.PIPE, text=True, start_new_session=True)
                    ready, _, _ = select.select([music_browser.stdout], [], [], 90)
                    if not ready: raise RuntimeError('Prohlížeč nezařadil zkušební úlohu.')
                    line = music_browser.stdout.readline()
                    if not line: raise RuntimeError('Hudební prohlížeč skončil: ' + music_browser.stderr.read()[-2000:])
                    result = json.loads(line)
                    if result.get('stage') != 'queued' or not re.fullmatch('[a-f0-9-]{36}',result.get('job_id','')):
                        raise RuntimeError('Prohlížeč nevrátil identitu nové úlohy.')
                    job_id = result['job_id']
                else:
                    created = subprocess.run([*base, AGENT_ENQUEUE if args.agent_enqueue else ENQUEUE, json.dumps(request, ensure_ascii=False)], env=flatpak_env,
                                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, check=True)
                    result = json.loads(created.stdout)
                    if not result['ok'] or result['worker_started']:
                        raise RuntimeError('Úloha nezůstala ve frontě pro externí dohled.')
                    job_id = result['job_id']
                if args.kill_companion_during_generation:
                    recovery_client = subprocess.Popen([*base, RECOVERY_CLIENT, job_id], env=flatpak_env,
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                        start_new_session=True)
                    ready_deadline = time.monotonic() + 20
                    while not (test_data / '.recovery-client-ready').exists():
                        if recovery_client.poll() is not None:
                            raise RuntimeError('Klient obnovy skončil: ' + recovery_client.communicate()[1])
                        if time.monotonic() > ready_deadline:
                            raise RuntimeError('Klient obnovy se nespustil.')
                        time.sleep(.05)
                deadline = time.monotonic() + 180
                saw_working = False
                killed_companion = False
                kill_time = None
                source_rejected = False
                source_stop_seconds = None
                cancelled_from_flatpak = False
                cancel_pid_exited_at_terminal = None
                gpu_memory = []
                next_gpu_sample = 0.0
                observed_vulkan = False
                engine_started_at = None
                telemetry_during = None
                while time.monotonic() < deadline:
                    if watcher.poll() is not None:
                        raise RuntimeError('Externí dohled skončil před dokončením.')
                    job = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job_id)
                    if job['status'] == 'running':
                        if args.verify_gpu_telemetry and telemetry_during is None and engine_descendant(watcher.pid) is not None:
                            if engine_started_at is None:
                                engine_started_at = time.time()
                            current = observe_gpu(test_data)
                            if current and datetime.fromisoformat(current['observed_at']).timestamp() >= engine_started_at:
                                measured = read_flatpak_gpu()
                                if not valid_gpu(measured):
                                    raise RuntimeError('GPU údaj ve Flatpaku během generování nesouhlasí.')
                                telemetry_during = measured
                        logs = list((test_data / 'music-staging').glob(f'{job_id}-*/worker.log'))
                        if len(logs) == 1:
                            try:
                                observed_vulkan |= b'[Load] LM backend: Vulkan0' in logs[0].read_bytes()
                            except OSError:
                                pass
                        if args.measure_own_gpu_memory and time.monotonic() >= next_gpu_sample:
                            next_gpu_sample = time.monotonic() + 2
                            pid = engine_descendant(watcher.pid)
                            if pid is not None:
                                try:
                                    pidfd = os.pidfd_open(pid)
                                except ProcessLookupError:
                                    pidfd = None
                                if pidfd is not None:
                                    try:
                                        if engine_descendant(watcher.pid) == pid and not select.select([pidfd], [], [], 0)[0]:
                                            value = owned_gpu_memory_reported_mb(pid)
                                            if value is not None and not select.select([pidfd], [], [], 0)[0]:
                                                gpu_memory.append(value)
                                    finally:
                                        os.close(pidfd)
                    if job['status'] == 'running' and not saw_working:
                        probe = subprocess.run([*base, STATUS], env=flatpak_env, stdin=subprocess.DEVNULL,
                                               capture_output=True, text=True, timeout=20, check=True)
                        observed = json.loads(probe.stdout)
                        saw_working = observed['state'] == 'recent' and observed['phase'] == 'working'
                    if args.kill_companion_during_generation and saw_working:
                        if args.measure_own_gpu_memory and (not observed_vulkan or not any(value > 0 for value in gpu_memory)):
                            time.sleep(.1)
                            continue
                        engine_pid = engine_descendant(watcher.pid)
                        if engine_pid is not None:
                            worker_pair = music_worker_ancestor(engine_pid, watcher.pid)
                            if worker_pair is None:
                                continue
                            worker_pid, real_watcher_pid = worker_pair
                            try:
                                pidfd = os.pidfd_open(engine_pid)
                            except ProcessLookupError:
                                continue
                            try:
                                worker_pidfd = os.pidfd_open(worker_pid)
                            except ProcessLookupError:
                                os.close(pidfd)
                                continue
                            try:
                                # Recheck ancestry after opening the stable handle;
                                # a PID alone can be reused between observations.
                                if engine_descendant(watcher.pid) != engine_pid or music_worker_ancestor(engine_pid, watcher.pid) != worker_pair:
                                    continue
                                kill_time = time.monotonic()
                                if args.kill_watcher_instead:
                                    watcher_pidfd = os.pidfd_open(real_watcher_pid)
                                    try:
                                        if music_worker_ancestor(engine_pid, watcher.pid) != worker_pair:
                                            continue
                                        signal.pidfd_send_signal(watcher_pidfd, signal.SIGKILL)
                                    finally:
                                        os.close(watcher_pidfd)
                                else:
                                    os.kill(watcher.pid, signal.SIGKILL)
                                watcher.wait(timeout=10)
                                killed_companion = True
                                if not select.select([pidfd], [], [], 30)[0]:
                                    signal.pidfd_send_signal(pidfd, signal.SIGTERM)
                                    raise RuntimeError('Engine se po pádu dohledu neukončil.')
                                if not select.select([worker_pidfd], [], [], 10)[0]:
                                    signal.pidfd_send_signal(worker_pidfd, signal.SIGTERM)
                                    raise RuntimeError('Pracovní proces po pádu dohledu zůstal spuštěný.')
                            finally:
                                os.close(pidfd)
                                os.close(worker_pidfd)
                            break
                    if args.reject_source_during_generation and job['status'] == 'running' and saw_working and not source_rejected:
                        logs = list((test_data / 'music-staging').glob(f'{job_id}-*/worker.log'))
                        if len(logs) != 1:
                            time.sleep(.1)
                            continue
                        log = logs[0].read_bytes()
                        # Ensure this is active semantic inference on the
                        # selected Vulkan backend, not only process startup.
                        if b'[Load] LM backend: Vulkan0' not in log or b'[AR] Semantic 100/' not in log:
                            time.sleep(.1)
                            continue
                        engine_pid = engine_descendant(watcher.pid)
                        if engine_pid is not None:
                            try:
                                pidfd = os.pidfd_open(engine_pid)
                            except ProcessLookupError:
                                continue
                            try:
                                if engine_descendant(watcher.pid) != engine_pid or select.select([pidfd], [], [], 0)[0]:
                                    continue
                                changed_at = time.monotonic()
                                response = client.post(f"/api/v1/articles/{article['id']}/decision",
                                                       json={'decision': 'rejected'})
                                if response.status_code != 200:
                                    raise RuntimeError('Zkušební zdroj nelze odmítnout.')
                                if args.reselect_rejected_source:
                                    response = client.post(f"/api/v1/articles/{article['id']}/decision",
                                                           json={'decision': 'selected'})
                                    if response.status_code != 200:
                                        raise RuntimeError('Zkušební zdroj nelze znovu vybrat.')
                                source_rejected = True
                                if not select.select([pidfd], [], [], 30)[0]:
                                    raise RuntimeError('Engine se po odmítnutí zdroje včas neukončil.')
                                source_stop_seconds = round(time.monotonic() - changed_at, 2)
                            finally:
                                os.close(pidfd)
                    if args.cancel_during_generation and job['status'] == 'running' and saw_working and not cancelled_from_flatpak:
                        logs = list((test_data / 'music-staging').glob(f'{job_id}-*/worker.log'))
                        if len(logs) != 1:
                            time.sleep(.1)
                            continue
                        log = logs[0].read_bytes()
                        if b'[Load] LM backend: Vulkan0' not in log or b'[AR] Semantic 100/' not in log:
                            time.sleep(.1)
                            continue
                        engine_pid = engine_descendant(watcher.pid)
                        if engine_pid is None:
                            continue
                        try:
                            pidfd = os.pidfd_open(engine_pid)
                        except ProcessLookupError:
                            continue
                        try:
                            if engine_descendant(watcher.pid) != engine_pid or select.select([pidfd], [], [], 0)[0]:
                                continue
                            cancel = subprocess.run([*base, CANCEL_JOB, job_id], env=flatpak_env,
                                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40, check=True)
                            reply = json.loads(cancel.stdout)
                            if reply.get('status') not in ('cancel_requested', 'cancelled'):
                                raise RuntimeError('Flatpak nepotvrdil přijetí storna.')
                            cancelled_from_flatpak = True
                            stop_deadline = time.monotonic() + 30
                            while time.monotonic() < stop_deadline:
                                job = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job_id)
                                if job['status'] not in ('running', 'cancel_requested'):
                                    break
                                time.sleep(.1)
                            if job['status'] != 'cancelled':
                                raise RuntimeError('Storno neskončilo očekávaným stavem.')
                            cancel_pid_exited_at_terminal = bool(select.select([pidfd], [], [], 0)[0])
                            if not cancel_pid_exited_at_terminal:
                                raise RuntimeError('Storno bylo potvrzeno před ukončením enginu.')
                        finally:
                            os.close(pidfd)
                        break
                    if job['status'] == 'succeeded':
                        break
                    if job['status'] in ('failed', 'cancelled', 'interrupted'):
                        if args.reject_source_during_generation and source_rejected and job['status'] == 'failed':
                            break
                        raise RuntimeError('Zkušební úloha nedoběhla: ' + job['status'])
                    time.sleep(0.5)
                else:
                    raise RuntimeError('Pracovní proces překročil časový limit.')
                if args.kill_companion_during_generation:
                    if not killed_companion:
                        raise RuntimeError(f'Nepodařilo se zachytit vlastní engine: dohled={saw_working}, Vulkan={observed_vulkan}, vzorky_GPU={len(gpu_memory)}, poslední_stav={job["status"]}.')
                    recovery_stdout, recovery_stderr = recovery_client.communicate(timeout=90)
                    if recovery_client.returncode != 0:
                        raise RuntimeError('Obnova ve Flatpaku neproběhla: ' + recovery_stderr)
                    recovery = json.loads(recovery_stdout)
                    if (recovery['job_status'] != 'interrupted' or recovery['result_id'] is not None
                            or recovery['watcher_state'] != 'offline' or recovery['track_published']):
                        raise RuntimeError('Obnova úlohy vrátila neočekávaný stav.')
                    summary = {'ok': True, 'bundle_sha256': args.bundle_sha256, 'deb_sha256': args.deb_sha256,
                               'flatpak_queued': True, 'host_worker_separate': True,
                               'companion_killed_during_engine': not args.kill_watcher_instead,
                               'actual_watcher_killed_during_engine': args.kill_watcher_instead, 'owned_engine_exited': True,
                               'owned_worker_exited': True, 'vulkan_backend_observed': observed_vulkan,
                               'owned_gpu_memory_reported_mb_samples': gpu_memory,
                               'job_status_at_stop': job['status'],
                               'job_status_after_recovery': recovery['job_status'],
                               'watcher_state_after_recovery': recovery['watcher_state'],
                               'track_published': recovery['track_published'],
                               'recovery_seconds_after_kill': round(time.monotonic() - kill_time, 2),
                               'elapsed_seconds': round(time.monotonic() - start, 2)}
                    if args.retry_after_recovery:
                        if watcher.returncode != (1 if args.kill_watcher_instead else -signal.SIGKILL):
                            raise RuntimeError('Testovací spouštěč neskončil očekávaným signálem.')
                        retry_key = str(uuid4())
                        if args.verify_recovery_ui:
                            ui_base = [arg for arg in base if arg != '--unshare=network']
                            ui_base.insert(ui_base.index('--nodevice=all'), '--share=network')
                            music_ui = subprocess.Popen([*ui_base, GPU_UI_SERVER], env=flatpak_env, stdin=subprocess.PIPE,
                                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
                            ready, _, _ = select.select([music_ui.stdout], [], [], 40)
                            if not ready: raise RuntimeError('Zkušební UI obnovy se nespustilo.')
                            line = music_ui.stdout.readline()
                            if not line: raise RuntimeError('Zkušební UI obnovy skončilo: ' + music_ui.stderr.read()[-2000:])
                            config = json.loads(line)
                            config.update({'chromium': str(args.chromium.resolve(strict=True)), 'job_id': job_id, 'expect_prevent_early_end': args.prevent_early_end})
                            browser = subprocess.run(['node', str(Path(__file__).with_name('flatpak_recovery_gpu_browser.cjs'))],
                                                     input=json.dumps(config), capture_output=True, text=True, timeout=90)
                            if browser.returncode: raise RuntimeError('Prohlížeč obnovy selhal: ' + browser.stderr[-2000:])
                            ui_result = json.loads(browser.stdout)
                            if not ui_result.get('ok'): raise RuntimeError('Prohlížeč obnovu nepotvrdil.')
                            child_id = ui_result['retry_id']
                            music_ui.communicate(input='done\n', timeout=25)
                            if music_ui.returncode: raise RuntimeError('Zkušební UI obnovy se neukončilo.')
                            summary['retry_in_packaged_browser'] = True
                            summary['retry_browser_writes'] = ui_result['writes']
                            summary['retry_input_preserved'] = ui_result['input_preserved']
                            summary['prevent_early_end_requested_and_preserved'] = ui_result['prevent_early_end']
                        else:
                            retried = subprocess.run([*base, RETRY_ENQUEUE, job_id, retry_key], env=flatpak_env,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, check=True)
                            child_id = json.loads(retried.stdout)['job_id']
                        if child_id == job_id:
                            raise RuntimeError('Opakování musí mít nový identifikátor.')
                        (root / 'companion-ready').unlink(missing_ok=True)
                        watcher = subprocess.Popen([str(extracted / 'usr/bin/newsrs-prototype'), 'flatpak-worker',
                            '--data-dir', str(test_data)], env=worker_env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                        deadline = time.monotonic() + 180
                        while time.monotonic() < deadline:
                            if watcher.poll() is not None:
                                raise RuntimeError('Spouštěč opakování skončil před dokončením.')
                            jobs = {item['id']: item for item in client.get('/api/v1/music/jobs').json()}
                            child = jobs[child_id]
                            if child['status'] == 'succeeded':
                                break
                            if child['status'] in ('failed', 'cancelled', 'interrupted'):
                                raise RuntimeError('Opakování nedoběhlo: ' + child['status'])
                            time.sleep(.5)
                        else:
                            raise RuntimeError('Opakování překročilo časový limit.')
                        if (jobs[job_id]['status'] != 'interrupted' or jobs[job_id]['retry_job_id'] != child_id
                                or child['retry_of_job_id'] != job_id):
                            raise RuntimeError('Vazba opakování nesouhlasí.')
                        audio = test_data / 'music-artifacts' / f'{child_id}.wav'
                        audio_hash = hashlib.sha256(audio.read_bytes()).hexdigest()
                        with wave.open(str(audio), 'rb') as decoded:
                            frames, rate, channels, sample_width = decoded.getnframes(), decoded.getframerate(), decoded.getnchannels(), decoded.getsampwidth()
                            if rate != 48000 or channels != 2 or sample_width != 2 or frames <= 0:
                                raise RuntimeError('Opakovaný zvuk nemá očekávaný formát.')
                            nonzero = False
                            while chunk := decoded.readframes(16384):
                                nonzero |= any(chunk)
                            if not nonzero:
                                raise RuntimeError('Opakovaný zvuk je tichý.')
                        reread = subprocess.run([*base, READ, child_id], env=flatpak_env, stdin=subprocess.DEVNULL,
                                                capture_output=True, text=True, timeout=40, check=True)
                        result = json.loads(reread.stdout)
                        tracks = client.get('/api/v1/tracks').json()
                        if not result['ok'] or result['sha256'] != audio_hash or [item['id'] for item in tracks] != [child_id]:
                            raise RuntimeError('Opakovaný zvuk nebo počet publikovaných skladeb nesouhlasí.')
                        summary.update({'explicit_retry_created': True, 'retry_link_preserved': True,
                                        'retry_status': child['status'], 'published_tracks': len(tracks),
                                        'retry_audio_sha256': audio_hash, 'retry_audio_frames': frames,
                                        'retry_audio_sample_rate': rate, 'retry_audio_channels': channels, 'retry_audio_nonzero': nonzero,
                                        'elapsed_seconds': round(time.monotonic() - start, 2)})
                elif args.cancel_during_generation:
                    if not cancelled_from_flatpak or not cancel_pid_exited_at_terminal or job['result_id'] is not None:
                        raise RuntimeError('Storno nedoložilo očekávané ukončení.')
                    reread = subprocess.run([*base, REJECTED_READ, job_id], env=flatpak_env,
                                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40, check=True)
                    result = json.loads(reread.stdout)
                    if (result['status'] != 'cancelled' or result['result_id'] is not None or result['track_published']
                            or list((test_data / 'music-artifacts').glob('*.wav'))):
                        raise RuntimeError('Stornovaná úloha vytvořila neočekávaný výsledek.')
                    summary = {'ok':True, 'bundle_sha256':args.bundle_sha256, 'deb_sha256':args.deb_sha256,
                               'flatpak_queued':True, 'host_worker_separate':True, 'cancel_requested_from_flatpak':True,
                               'semantic_inference_on_vulkan_observed':True, 'engine_exited_when_cancelled_observed':True,
                               'job_status':result['status'], 'track_published':result['track_published'],
                               'flatpak_verified_status':True, 'elapsed_seconds':round(time.monotonic()-start, 2)}
                elif args.reject_source_during_generation:
                    if not source_rejected or job['failure_code'] != 'source_changed' or job['result_id'] is not None:
                        raise RuntimeError('Odmítnutý zdroj nevedl k očekávanému ukončení.')
                    reread = subprocess.run([*base, REJECTED_READ, job_id], env=flatpak_env,
                                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40, check=True)
                    result = json.loads(reread.stdout)
                    if (result['status'] != 'failed' or result['failure_code'] != 'source_changed'
                            or result['result_id'] is not None or result['track_published']
                            or list((test_data / 'music-artifacts').glob('*.wav'))):
                        raise RuntimeError('Změněný zdroj vedl k neočekávanému výsledku.')
                    summary = {'ok': True, 'bundle_sha256': args.bundle_sha256, 'deb_sha256': args.deb_sha256,
                               'flatpak_queued': True, 'host_worker_separate': True,
                               'semantic_inference_on_vulkan_observed': True,
                               'source_rejected_while_owned_engine_alive': True,
                               'source_reselected': args.reselect_rejected_source,
                               'owned_engine_exited': True, 'seconds_from_rejection_to_exit': source_stop_seconds,
                               'job_status': result['status'], 'failure_code': result['failure_code'],
                               'track_published': result['track_published'],
                               'flatpak_verified_status': True, 'requested_duration_seconds': request['duration_seconds'],
                               'requested_steps': request['steps'], 'elapsed_seconds': round(time.monotonic() - start, 2)}
                else:
                    audio = test_data / 'music-artifacts' / f'{job_id}.wav'
                    audio_hash = hashlib.sha256(audio.read_bytes()).hexdigest()
                    with wave.open(str(audio), 'rb') as wav:
                        metadata = {'channels': wav.getnchannels(), 'sample_rate': wav.getframerate(),
                                    'sample_width': wav.getsampwidth(), 'frames': wav.getnframes()}
                    read = subprocess.run([*base, READ, job_id], env=flatpak_env, stdin=subprocess.DEVNULL,
                                          capture_output=True, text=True, timeout=40, check=True)
                    received = json.loads(read.stdout)
                    if not saw_working or not received['ok'] or received['sha256'] != audio_hash:
                        raise RuntimeError('Výsledek mezi prostředími nesouhlasí.')
                    if job['model'] != args.model:
                        raise RuntimeError('Výsledná úloha nemá zvolenou variantu modelu.')
                    if args.agent_enqueue and job.get('queue_origin') != 'agent':
                        raise RuntimeError('Původ úlohy z agentního API se nezachoval.')
                    review = None
                    if args.agent_review:
                        reviewed=subprocess.run([*base, AGENT_REVIEW, job_id],env=flatpak_env,stdin=subprocess.DEVNULL,
                                                capture_output=True,text=True,timeout=90,check=True)
                        review=json.loads(reviewed.stdout)
                        if not review.get('ok') or review.get('audio_sha256') != audio_hash:
                            raise RuntimeError('MCP kontrola vygenerované skladby nesouhlasí.')
                    if args.prevent_early_end and (job.get('prevent_early_end') is not True or abs(metadata['frames'] / metadata['sample_rate'] - request['duration_seconds']) > .1):
                        raise RuntimeError('Volba nebo délka výsledné skladby nesouhlasí.')
                    if args.measure_own_gpu_memory and (not observed_vulkan or not any(v > 0 for v in gpu_memory)):
                        raise RuntimeError('Nepodařilo se doložit Vulkan0 a paměť vlastního GPU procesu.')
                    if args.verify_gpu_telemetry and telemetry_during is None:
                        raise RuntimeError('Čerstvé GPU měření během vlastního enginu nebylo zachyceno.')
                    summary = {'ok': True, 'bundle_sha256': args.bundle_sha256, 'deb_sha256': args.deb_sha256,
                               'prevent_early_end': args.prevent_early_end,
                               'flatpak_queued': True, 'host_worker_separate': True, 'companion_started_from_deb': True,
                               'flatpak_scoped_agent_enqueue': args.agent_enqueue,
                               'flatpak_agent_mcp_review': review,
                               'model': args.model, 'variant_downloaded_in_disposable_data': args.download_variant_to_test_data,
                               'engine_reported_vulkan0': observed_vulkan,
                               'owned_gpu_memory_reported_mb_samples': gpu_memory,
                               'saw_working': saw_working, 'audio_sha256': audio_hash, 'audio_bytes': audio.stat().st_size,
                               'elapsed_seconds': round(time.monotonic() - start, 2), **metadata}
                    if args.verify_gpu_telemetry:
                        summary['host_gpu_visible_in_flatpak_before_and_during_engine'] = True
                        summary['gpu_during_engine'] = telemetry_during
                    if args.verify_music_ui:
                        output, errors = music_browser.communicate(input='approve\n', timeout=80)
                        if music_browser.returncode: raise RuntimeError('Hudební prohlížeč selhal: ' + errors[-2000:])
                        browser_result = json.loads(output)
                        if not browser_result.get('ok') or browser_result.get('job_id') != job_id:
                            raise RuntimeError('Výsledek hudebního prohlížeče nesouhlasí.')
                        playlist = client.get('/api/v1/playlist')
                        if playlist.status_code != 200 or not any(entry['artifact_id'] == job_id and entry['approved'] for entry in playlist.json()['entries']):
                            raise RuntimeError('Schválená skladba se neuložila do playlistu.')
                        summary['music_browser'] = browser_result
                        music_ui.communicate(input='done\n', timeout=25)
                        if music_ui.returncode: raise RuntimeError('Hudební UI se neukončilo.')
                    if args.verify_gpu_ui:
                        ui_base = [arg for arg in base if arg != '--unshare=network']
                        ui_base.insert(ui_base.index('--nodevice=all'), '--share=network')
                        ui = subprocess.Popen([*ui_base, GPU_UI_SERVER], env=flatpak_env, stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
                        try:
                            ready, _, _ = select.select([ui.stdout], [], [], 40)
                            if not ready: raise RuntimeError('Zkušební UI se nespustilo.')
                            line = ui.stdout.readline()
                            if not line: raise RuntimeError('Zkušební UI skončilo: ' + ui.stderr.read()[-2000:])
                            config = json.loads(line)
                            config.update({'chromium':str(args.chromium.resolve(strict=True)), 'gpuName':host_gpu[0]['name'], 'gpuIndex':host_gpu[0]['index']})
                            browser = subprocess.run(['node',str(Path(__file__).with_name('flatpak_gpu_browser.cjs'))],
                                input=json.dumps(config), capture_output=True, text=True, timeout=60)
                            if browser.returncode: raise RuntimeError('Zkušební prohlížeč selhal: ' + browser.stderr[-2000:])
                            ui_result = json.loads(browser.stdout)
                            if not ui_result.get('gpu_name_and_source_visible') or not ui_result.get('gpu_sample_time_visible'):
                                raise RuntimeError('Zkušební UI nezobrazilo GPU nebo čas měření.')
                            ui.communicate(input='done\n', timeout=25)
                            if ui.returncode: raise RuntimeError('Zkušební UI se neukončilo.')
                            summary['packaged_ui_displays_gpu_source_and_time'] = True
                        finally:
                            if ui.poll() is None:
                                ui.terminate()
                                try: ui.communicate(timeout=10)
                                except subprocess.TimeoutExpired: ui.kill(); ui.communicate(timeout=10)
            finally:
                if music_browser and music_browser.poll() is None:
                    music_browser.terminate()
                    try: music_browser.communicate(timeout=10)
                    except subprocess.TimeoutExpired: music_browser.kill(); music_browser.communicate(timeout=10)
                if music_ui and music_ui.poll() is None:
                    music_ui.terminate()
                    try: music_ui.communicate(timeout=10)
                    except subprocess.TimeoutExpired: music_ui.kill(); music_ui.communicate(timeout=10)
                if recovery_client and recovery_client.poll() is None:
                    recovery_client.terminate()
                    try:
                        recovery_client.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        recovery_client.kill()
                        recovery_client.wait(timeout=10)
                if watcher and watcher.poll() is None:
                    (root / 'companion-stop').touch()
                    try:
                        watcher.wait(timeout=35)
                    except subprocess.TimeoutExpired:
                        watcher.kill()
                        watcher.wait(timeout=10)
                engine.dispose()
            if args.verify_gpu_telemetry:
                after = read_flatpak_gpu()
                if after.get('devices') is not None or 'observed_at' in after:
                    raise RuntimeError('Flatpak po zastavení dohledu dál uvádí starý GPU údaj.')
                summary['gpu_unavailable_after_watcher_stop'] = True
            expected_exit = (1 if args.kill_watcher_instead else -signal.SIGKILL) if args.kill_companion_during_generation and not args.retry_after_recovery else 0
            deadline = time.monotonic() + 15
            while observe(test_data)['state'] != 'offline' and time.monotonic() < deadline:
                time.sleep(0.05)
            if summary is None or watcher.returncode != expected_exit or observe(test_data)['state'] != 'offline':
                raise RuntimeError('Hostitelský dohled se neukončil správně.')
            summary['companion_stopped'] = True
            print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
