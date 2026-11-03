#!/usr/bin/env python3
"""Download pinned variants into disposable data and exercise the real GPU worker."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
import wave

from pytest import MonkeyPatch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend/tests'))
from newsrs.model_catalog import FILES, MODEL_IDS, REVISION
from newsrs.model_downloads import managed_directory_fd, manager
import newsrs
from test_job_queue import fixture_queue


def checksum(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        while chunk := source.read(1024 * 1024): digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-gpu-download', action='store_true')
    parser.add_argument('--models', nargs='+', choices=['yue2-3b-q5_k_m', 'yue2-3b-q6_k'], required=True)
    parser.add_argument('--backend-root', type=Path, default=ROOT/'backend')
    args = parser.parse_args()
    if not args.run_isolated_gpu_download: parser.error('Explicit --run-isolated-gpu-download is required.')
    if len(set(args.models)) != len(args.models): parser.error('Duplicate model.')
    backend = args.backend_root.resolve(strict=True)
    if not Path(newsrs.__file__).resolve().is_relative_to(backend): parser.error('Wrong backend loaded.')
    base = ROOT / 'data/spikes'
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='yue-variants-test-', dir=base) as temporary:
        root = Path(temporary); root.chmod(0o700)
        with MonkeyPatch.context() as monkeypatch:
            monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
            database, engine, queue, spec, client, _, _, _, lyric = fixture_queue(root, monkeypatch)
            try:
                assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code == 200
                directory = managed_directory_fd(); os.close(directory)
                models = root / 'models' / 'yue2-gguf' / REVISION
                source = Path.home() / '.local/share/localhost-recording-studio/models/yue2-3b/gguf' / FILES[1].name
                target = models / FILES[1].name
                shutil.copyfile(source, target); target.chmod(0o600)
                if checksum(target) != FILES[1].sha256: raise RuntimeError('Local VAE does not match pinned revision')
                results = []
                for model in args.models:
                    print(f'Preparing {model}', file=sys.stderr, flush=True)
                    started = time.monotonic()
                    response = client.post('/api/v1/models/download', json={'model': model})
                    if response.status_code != 202: raise RuntimeError('Download start failed: '+response.text)
                    deadline = time.monotonic() + 3600
                    while manager.status()['running']:
                        if time.monotonic() >= deadline:
                            manager.cancel(); raise RuntimeError('Download timeout')
                        status = manager.status()
                        print(f"{model}: {status['state']} {status['bytes']} bytes", file=sys.stderr, flush=True)
                        time.sleep(10)
                    status = manager.status()
                    if status['state'] != 'complete': raise RuntimeError('Download failed: '+str(status['error']))
                    downloaded = round(time.monotonic()-started, 2)
                    expected = MODEL_IDS[model]
                    if checksum(models / expected.name) != expected.sha256: raise RuntimeError('Downloaded model hash mismatch')
                    catalog = client.get('/api/v1/models').json()
                    selected = client.post('/api/v1/models/select', json={'source':'managed', 'model':model,
                                                                          'expected_revision':catalog['preference_revision']})
                    if selected.status_code != 200: raise RuntimeError('Selection failed: '+selected.text)
                    payload = {'request_key':str(uuid4()), 'lyric_document_id':lyric['id'], 'lyric_revision_id':spec.lyric_revision_id,
                               'duration_seconds':10, 'steps':8, 'seed':42, 'style':'Czech melodic pop', 'model':model}
                    queued = client.post('/api/v1/music/jobs', json=payload)
                    if queued.status_code != 200: raise RuntimeError('Queue failed: '+queued.text)
                    job_id = queued.json()['job_id']
                    env = os.environ.copy(); env['NEWSRS_DATA_DIR'] = str(root); env['PYTHONPATH'] = str(backend)
                    started = time.monotonic()
                    worker = subprocess.run([sys.executable, '-m', 'newsrs.music_daemon'], env=env, timeout=600,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    job = queue.get(job_id)
                    if worker.returncode != 0 or job.status != 'succeeded' or job.model != model:
                        raise RuntimeError(f'Worker failed: {worker.returncode}, {job.status}, {job.failure_code}')
                    output = root/'music-artifacts'/f'{job_id}.wav'
                    with wave.open(str(output), 'rb') as audio:
                        shape = {'channels':audio.getnchannels(), 'rate':audio.getframerate(), 'frames':audio.getnframes()}
                    if shape['channels'] != 2 or shape['rate'] != 48000 or shape['frames'] <= 0:
                        raise RuntimeError('Invalid WAV output')
                    results.append({'model':model,'model_sha256':expected.sha256,'model_size':expected.size,
                                    'download_seconds':downloaded,'worker_seconds':round(time.monotonic()-started,2),
                                    'wav':shape,'wav_sha256':checksum(output),'queue_model_matches':True})
                    (models/expected.name).unlink()
                print(json.dumps({'ok':True, 'model_license_acknowledgment':'isolated test data only',
                                  'real_network_download':True,'engine':'local Recording Studio yue2.cpp',
                                  'vae_sha256':FILES[1].sha256,'results':results,
                                  'synthetic_lyrics':True,'source_installation_unchanged':True,
                                  'packaged_backend':backend != (ROOT/'backend').resolve()},indent=2))
            finally:
                manager.close(); engine.dispose()


if __name__ == '__main__': main()
