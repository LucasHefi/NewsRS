#!/usr/bin/env python3
"""Test packaged Flatpak API -> separate DEB worker -> local GPU with synthetic data.

Runs no OBS and opens no physical audio device. A fake model-license
acknowledgement exists only in the disposable test database.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4
import wave

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from flatpak_host_worker_smoke import ENQUEUE, READ, STATUS
from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.model_catalog import LICENSE_URL, REPOSITORY, REVISION
from newsrs.models import ModelLicenseAcknowledgment
from newsrs.music_runtime import selected_runtime
from newsrs.music_watch_status import observe
from newsrs.rss_fetch import FeedResponse


APP_ID = 'io.github.LucasHefi.NewsRS'


def checked_file(path: Path, digest: str) -> Path:
    path = path.resolve(strict=True)
    if not re.fullmatch('[a-f0-9]{64}', digest) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError('Nesouhlasí kontrolní součet balíčku.')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--bundle-sha256', required=True)
    parser.add_argument('--deb', type=Path, required=True)
    parser.add_argument('--deb-sha256', required=True)
    parser.add_argument('--run-synthetic-gpu', action='store_true')
    args = parser.parse_args()
    if not args.run_synthetic_gpu:
        parser.error('Explicitní --run-synthetic-gpu je nutný pro spuštění modelu na GPU.')
    bundle = checked_file(args.bundle, args.bundle_sha256)
    deb = checked_file(args.deb, args.deb_sha256)
    real_home = Path.home()
    start = time.monotonic()

    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-bundle-gpu-') as temporary:
        root = Path(temporary)
        test_data, home, xdg_data, config, cache, xdg_runtime, installation, extracted = (
            root / name for name in ('data', 'home', 'xdg-data', 'config', 'cache', 'runtime', 'installation', 'deb'))
        for path in (test_data, home, xdg_data, config, cache, xdg_runtime, installation, extracted):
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
        packaged_python = extracted / 'usr/lib/newsrs-prototype/python'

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
            try:
                with Session(engine) as session:
                    session.add(ModelLicenseAcknowledgment(repository=REPOSITORY, revision=REVISION,
                                license_id='cc-by-nc-4.0', license_url=LICENSE_URL))
                    session.commit()
                runtime = selected_runtime()
                if runtime is None or runtime.model.parent != runtime.vae.parent:
                    raise RuntimeError('Známý lokální engine a model nejsou dostupné.')
                base = ['flatpak', 'run', '--user', '--branch=prototype', '--sandbox', '--no-session-bus',
                        '--unshare=network', '--nodevice=all', f'--filesystem={test_data}:rw',
                        f'--filesystem={runtime.engine_dir}:ro', f'--filesystem={runtime.model.parent}:ro',
                        f'--env=HOME={real_home}', '--env=PYTHONDONTWRITEBYTECODE=1',
                        '--env=NEWSRS_MUSIC_WORKER_MODE=external', f'--env=NEWSRS_DATA_DIR={test_data}',
                        '--env=PYTHONPATH=/app/lib/newsrs/python', '--command=python3', APP_ID, '-c']
                worker_env = {'HOME': str(real_home), 'PATH': '/usr/local/bin:/usr/bin:/bin', 'LANG': 'C.UTF-8',
                              'NEWSRS_DATA_DIR': str(test_data), 'PYTHONPATH': str(packaged_python),
                              'PYTHONDONTWRITEBYTECODE': '1'}
                watcher = subprocess.Popen(['/usr/bin/python3.14', '-s', '-m', 'newsrs.music_watch', '--run',
                                            '--poll-seconds', '1'], env=worker_env, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                for _ in range(100):
                    if watcher.poll() is not None:
                        raise RuntimeError('Externí dohled nelze spustit.')
                    if observe(test_data)['state'] == 'recent':
                        break
                    time.sleep(0.05)
                else:
                    raise RuntimeError('Externí dohled neoznámil stav.')
                request = {'request_key': str(uuid4()), 'lyric_document_id': lyric['id'],
                           'lyric_revision_id': lyric['current']['id'], 'style': 'Czech language, melodic pop',
                           'duration_seconds': 10, 'steps': 8, 'seed': 42}
                created = subprocess.run([*base, ENQUEUE, json.dumps(request, ensure_ascii=False)], env=flatpak_env,
                                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, check=True)
                result = json.loads(created.stdout)
                if not result['ok'] or result['worker_started']:
                    raise RuntimeError('Úloha nezůstala ve frontě pro externí dohled.')
                job_id = result['job_id']
                deadline = time.monotonic() + 180
                saw_working = False
                while time.monotonic() < deadline:
                    if watcher.poll() is not None:
                        raise RuntimeError('Externí dohled skončil před dokončením.')
                    job = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job_id)
                    if job['status'] == 'running' and not saw_working:
                        probe = subprocess.run([*base, STATUS], env=flatpak_env, stdin=subprocess.DEVNULL,
                                               capture_output=True, text=True, timeout=20, check=True)
                        observed = json.loads(probe.stdout)
                        saw_working = observed['state'] == 'recent' and observed['phase'] == 'working'
                    if job['status'] == 'succeeded':
                        break
                    if job['status'] in ('failed', 'cancelled', 'interrupted'):
                        raise RuntimeError('Zkušební úloha nedoběhla: ' + job['status'])
                    time.sleep(0.5)
                else:
                    raise RuntimeError('Pracovní proces překročil časový limit.')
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
                print(json.dumps({'ok': True, 'bundle_sha256': args.bundle_sha256, 'deb_sha256': args.deb_sha256,
                                  'flatpak_queued': True, 'host_worker_separate': True, 'saw_working': saw_working,
                                  'audio_sha256': audio_hash, 'audio_bytes': audio.stat().st_size,
                                  'elapsed_seconds': round(time.monotonic() - start, 2), **metadata}, indent=2))
            finally:
                if watcher and watcher.poll() is None:
                    watcher.terminate()
                    try:
                        watcher.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        watcher.kill()
                        watcher.wait(timeout=10)
                engine.dispose()


if __name__ == '__main__':
    main()
