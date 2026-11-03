#!/usr/bin/env python3
"""Exercise a synthetic Flatpak API -> host queue watcher -> worker -> API path.

This uses the real local GPU and operator-provided YuE2 files. It starts no OBS,
opens no audio device or network, and deletes only its own temporary test data.
The host watcher is explicitly started for this test and monitors only its
temporary database. It is not an installed NewsRS Flatpak integration.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4
import wave

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.model_catalog import LICENSE_URL, REPOSITORY, REVISION
from newsrs.models import ModelLicenseAcknowledgment
from newsrs.music_runtime import selected_runtime
from newsrs.music_watch_status import observe
from newsrs.rss_fetch import FeedResponse


ENQUEUE = r'''
import json, sys
from fastapi.testclient import TestClient
from newsrs.main import app

client = TestClient(app)
status = client.get('/api/v1/music/runtime').json().get('external_worker')
if not status or status.get('state') != 'recent':
    print(json.dumps({'ok': False, 'reason': 'watcher_not_recent'}))
    sys.exit(1)
response = client.post('/api/v1/music/jobs', json=json.loads(sys.argv[1]))
body = response.json()
if response.status_code != 200 or not body.get('created') or body.get('worker_started') or body.get('status') != 'queued' or body.get('worker_mode') != 'external':
    print(json.dumps({'ok': False, 'http_status': response.status_code}))
    sys.exit(1)
print(json.dumps({'ok': True, 'job_id': body['job_id'], 'worker_started': body['worker_started'], 'watcher': status['state']}))
'''

READ = r'''
import hashlib, json, sys
from fastapi.testclient import TestClient
from newsrs.main import app

client = TestClient(app)
job_id = sys.argv[1]
jobs = client.get('/api/v1/music/jobs').json()
tracks = client.get('/api/v1/tracks').json()
job = next((item for item in jobs if item['id'] == job_id), None)
track = next((item for item in tracks if item['id'] == job_id), None)
audio = client.get(f'/api/v1/tracks/{job_id}/audio')
status = client.get('/api/v1/music/runtime').json().get('external_worker')
ok = bool(job and job['status'] == 'succeeded' and job['result_id'] == job_id and track
          and track['status'] == 'draft' and track['file_present'] and audio.status_code == 200
          and audio.content.startswith(b'RIFF') and status and status['state'] == 'recent')
print(json.dumps({'ok': ok, 'status': job['status'] if job else None,
                  'bytes': len(audio.content), 'sha256': hashlib.sha256(audio.content).hexdigest(), 'watcher': status['state'] if status else None}))
sys.exit(0 if ok else 1)
'''

STATUS = r'''
import json
from fastapi.testclient import TestClient
from newsrs.main import app
response = TestClient(app).get('/api/v1/music/runtime')
print(json.dumps(response.json().get('external_worker')))
'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-gpu', action='store_true', help='Použít GPU a testovací data; nespouští OBS.')
    args = parser.parse_args()
    if not args.run_synthetic_gpu:
        parser.error('Test vyžaduje výslovné --run-synthetic-gpu.')
    workspace = Path(__file__).resolve().parents[2]
    backend = workspace / 'backend'
    site = workspace / '.venv' / 'lib' / f'python{sys.version_info.major}.{sys.version_info.minor}' / 'site-packages'
    if not site.is_dir():
        raise RuntimeError('Chybí vývojové závislosti.')
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-host-worker-') as directory:
        root = Path(directory)
        with patch.dict(os.environ, {'NEWSRS_DATA_DIR': str(root)}):
            database = root / 'newsrs.sqlite3'
            upgrade_database(database)
            client = TestClient(app)
            feed = client.post('/api/v1/feeds', json={'title': 'Testovací zdroj', 'url': 'https://example.org/feed'}).json()
            xml = b'<rss><channel><item><guid>probe</guid><title>Testovaci zprava</title><description>Fiktivni podklad</description></item></channel></rss>'
            with patch('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml, None, None, url)):
                assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
            article = client.get('/api/v1/articles').json()[0]
            assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}).status_code == 200
            lyric = client.post('/api/v1/lyrics', json={'article_id': article['id'], 'article_revision_id': article['current_revision_id'],
                'title': 'Zkušební píseň', 'body': '[verse]\nTohle je zkušební písnička.\nDnes si jenom zpíváme.\n'}).json()
            lyric = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id': lyric['current']['id']}).json()
            engine = create_sqlite_engine(database)
            try:
                # A synthetic acknowledgement in a disposable DB, not the user's decision.
                with Session(engine) as session:
                    session.add(ModelLicenseAcknowledgment(repository=REPOSITORY, revision=REVISION, license_id='cc-by-nc-4.0', license_url=LICENSE_URL))
                    session.commit()
                runtime = selected_runtime()
                if runtime is None:
                    raise RuntimeError('Testovaný lokální engine a model nejsou dostupné.')
                assert runtime.model.parent == runtime.vae.parent
                base = ['flatpak', 'run', '--sandbox', '--no-session-bus', '--unshare=network', '--nodevice=all',
                        f'--filesystem={root}:rw', f'--filesystem={backend}:ro', f'--filesystem={site}:ro',
                        f'--filesystem={runtime.engine_dir}:ro', f'--filesystem={runtime.model.parent}:ro',
                        '--env=PYTHONDONTWRITEBYTECODE=1', '--env=NEWSRS_MUSIC_WORKER_MODE=external', f'--env=NEWSRS_DATA_DIR={root}',
                        f'--env=PYTHONPATH={backend}:{site}', '--command=python3', 'com.obsproject.Studio', '-c']
                request = {'request_key': str(uuid4()), 'lyric_document_id': lyric['id'], 'lyric_revision_id': lyric['current']['id'],
                           'style': 'Czech language, melodic pop', 'duration_seconds': 10, 'steps': 8, 'seed': 42}
                env = {'HOME': str(Path.home()), 'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8',
                       'NEWSRS_DATA_DIR': str(root), 'PYTHONPATH': str(backend)}
                watcher = subprocess.Popen([sys.executable, '-m', 'newsrs.music_watch', '--run', '--poll-seconds', '1'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
                summary = None
                try:
                    for _ in range(100):
                        if watcher.poll() is not None: raise RuntimeError('Sledování fronty nelze spustit.')
                        if observe(root)['state'] == 'recent': break
                        time.sleep(0.05)
                    else: raise RuntimeError('Sledování fronty neoznámilo stav.')
                    created = subprocess.run([*base, ENQUEUE, json.dumps(request, ensure_ascii=False)], stdin=subprocess.DEVNULL,
                                             capture_output=True, text=True, timeout=90, check=True)
                    result = json.loads(created.stdout)
                    if not result['ok'] or result['worker_started']:
                        raise RuntimeError('Úloha ve Flatpaku nezůstala bezpečně ve frontě.')
                    job_id = result['job_id']
                    deadline = time.monotonic() + 180
                    saw_working = False
                    while time.monotonic() < deadline:
                        if watcher.poll() is not None:
                            raise RuntimeError('Sledování fronty skončilo před dokončením.')
                        jobs = client.get('/api/v1/music/jobs').json()
                        job = next(item for item in jobs if item['id'] == job_id)
                        if job['status'] == 'running' and not saw_working:
                            probe = subprocess.run([*base, STATUS], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20, check=True)
                            observed = json.loads(probe.stdout)
                            saw_working = observed['state'] == 'recent' and observed['phase'] == 'working'
                        if job['status'] == 'succeeded': break
                        if job['status'] in ('failed', 'cancelled', 'interrupted'):
                            raise RuntimeError('Zkušební úloha nedoběhla: ' + job['status'])
                        time.sleep(0.5)
                    else:
                        raise RuntimeError('Pracovní proces překročil časový limit.')
                    audio = root / 'music-artifacts' / f'{job_id}.wav'
                    digest = hashlib.sha256(audio.read_bytes()).hexdigest()
                    with wave.open(str(audio), 'rb') as wav:
                        metadata = {'channels': wav.getnchannels(), 'sample_rate': wav.getframerate(),
                                    'sample_width': wav.getsampwidth(), 'frames': wav.getnframes()}
                    read = subprocess.run([*base, READ, job_id], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                          timeout=40, check=True)
                    received = json.loads(read.stdout)
                    if not saw_working or not received['ok'] or received['sha256'] != digest or received['bytes'] != audio.stat().st_size:
                        raise RuntimeError('Výsledek mezi prostředími nesouhlasí.')
                    summary = {'ok': True, 'flatpak_queued': True, 'external_worker_mode': True,
                        'host_watcher_running': watcher.poll() is None, 'flatpak_read': received['ok'], 'bytes': received['bytes'],
                        'flatpak_saw_working': saw_working, 'sha256': digest, **metadata}
                finally:
                    if watcher.poll() is None:
                        watcher.terminate()
                        try: watcher.wait(timeout=12)
                        except subprocess.TimeoutExpired:
                            watcher.kill(); watcher.wait(timeout=8)
                offline = subprocess.run([*base, STATUS], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20, check=True)
                if json.loads(offline.stdout)['state'] != 'offline':
                    raise RuntimeError('Ukončení dohledu není ve Flatpaku viditelné.')
                summary['flatpak_saw_offline'] = True
                summary['elapsed_seconds'] = round(time.monotonic() - started, 2)
                print(json.dumps(summary, ensure_ascii=False))
            finally:
                engine.dispose()
    return 0


if __name__ == '__main__':
    sys.exit(main())
