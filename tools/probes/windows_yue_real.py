"""Opt-in pinned YuE2 CPU experiment on a disposable hosted Windows runner.

Downloads public pinned model files into temporary storage. It uses a fictional
test lyric and does not access user content, a public stream, or user accounts.
"""
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from urllib.parse import urljoin, urlsplit
import wave

import httpx

ALLOWED_HOSTS = {'huggingface.co', 'cas-bridge.xethub.hf.co', 'cdn-lfs.huggingface.co',
                 'us.aws.cdn.hf.co', 'eu.aws.cdn.hf.co'}


def download(client, url, destination, expected):
    for _ in range(6):
        parsed = urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname not in ALLOWED_HOSTS or parsed.port not in (None, 443)
                or parsed.username or parsed.password or parsed.fragment):
            raise RuntimeError('Unexpected model download host')
        with client.stream('GET', url, follow_redirects=False) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get('location')
                if not location: raise RuntimeError('Missing model redirect')
                url = urljoin(url, location)
                continue
            if response.status_code != 200: raise RuntimeError('Model download failed: HTTP '+str(response.status_code))
            digest = hashlib.sha256(); size = 0
            with destination.open('xb') as target:
                for block in response.iter_bytes(1024 * 1024):
                    size += len(block)
                    if size > expected.size: raise RuntimeError('Model download exceeded pinned size')
                    target.write(block); digest.update(block)
            if size != expected.size or digest.hexdigest() != expected.sha256:
                raise RuntimeError('Model download does not match the pinned manifest')
            return
    raise RuntimeError('Too many model redirects')


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'
            or len(sys.argv) != 3 or sys.argv[1] != '--run-real-cpu'):
        raise SystemExit('Requires explicit opt-in on a disposable GitHub-hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    binary = Path(sys.argv[2]).resolve(strict=True)
    if binary != runner/'yue-build'/'Release'/'yue-synth.exe':
        raise SystemExit('Expected the freshly built synthetic-test engine.')
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue, JobSpec
    from newsrs.migrate import upgrade_database
    from newsrs.model_catalog import FILES, REPOSITORY, REVISION
    from newsrs.windows_files import create_private_directory, hold_directory
    from newsrs.windows_yue_inputs import ExpectedInput
    from newsrs.windows_yue_supervisor import run_one
    from synthetic_restore_fixture import populate
    if shutil.disk_usage(runner).free < sum(item.size for item in FILES) + 3 * 1024**3:
        raise RuntimeError('Insufficient disposable disk space for pinned model test')
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-real-yue-', dir=runner) as temporary:
        root = Path(temporary); data = root/'data'
        with hold_directory(root): create_private_directory(data)
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        model_dir = root/'models'; model_dir.mkdir()
        started = time.monotonic()
        with httpx.Client(timeout=httpx.Timeout(60, connect=20), trust_env=True) as client:
            for item in FILES:
                print(json.dumps({'phase':'downloading', 'file':item.name, 'expected_bytes':item.size}), flush=True)
                url = f'https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{item.name}'
                download(client, url, model_dir/item.name, item)
                print(json.dumps({'phase':'download_verified', 'file':item.name, 'bytes':item.size}), flush=True)
        download_seconds = round(time.monotonic() - started, 2)
        upgrade_database(data/'newsrs.sqlite3')
        fixture = populate(data)
        database_engine = create_sqlite_engine(data/'newsrs.sqlite3')
        try:
            queue = JobQueue(database_engine)
            original = queue.get(fixture['queued_id'])
            with closing(sqlite3.connect(data/'newsrs.sqlite3')) as database:
                token, = database.execute('SELECT lease_token FROM generation_jobs WHERE id=?', (fixture['running_id'],)).fetchone()
            queue.cancel(fixture['running_id']); queue.acknowledge_cancel(fixture['running_id'], token)
            queue.cancel(fixture['queued_id'])
            job, _ = queue.enqueue('real-windows-yue-test', JobSpec(original.lyric_revision_id, 'yue2',
                'yue2-3b-q8_0', 10, 42, style='calm acoustic song', steps=4))
            def describe(path):
                with path.open('rb') as stream: digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                return ExpectedInput(path, path.stat().st_size, digest)
            expected = {'engine':describe(binary), 'model':ExpectedInput(model_dir/FILES[0].name, FILES[0].size, FILES[0].sha256),
                        'vae':ExpectedInput(model_dir/FILES[1].name, FILES[1].size, FILES[1].sha256)}
            for index, library in enumerate(sorted(binary.parent.glob('*.dll'))):
                expected[f'library_{index}'] = describe(library)
            started = time.monotonic()
            print(json.dumps({'phase':'generation_attempt', 'device':'CPU', 'timeout_seconds':1800}), flush=True)
            outcomes = []; errors = []; progress = []
            def generate():
                try: outcomes.append(run_one(queue, expected, data, model='yue2-3b-q8_0', device='CPU', timeout_seconds=1800))
                except Exception as error: errors.append(type(error).__name__)
            worker = threading.Thread(target=generate, name='real-yue-test', daemon=True); worker.start()
            while worker.is_alive():
                state = queue.get(job.id)
                if state.status == 'running' and state.progress is not None and (not progress or state.progress != progress[-1]):
                    progress.append(state.progress)
                    print(json.dumps({'phase':'nar_progress', 'step':round(state.progress * 4), 'steps':4}), flush=True)
                worker.join(timeout=1)
            if errors or len(outcomes) != 1:
                raise RuntimeError('Windows YuE2 coordinator failed: '+str(errors))
            result = outcomes[0]
            elapsed = round(time.monotonic() - started, 2)
            state = queue.get(job.id)
            if result.status != 'succeeded' or state.status != 'succeeded':
                print(json.dumps({'ok':False, 'status':result.status, 'job_status':state.status,
                                  'failure_code':state.failure_code, 'elapsed_seconds':elapsed,
                                  'download_seconds':download_seconds}), flush=True)
                raise RuntimeError('Actual Windows YuE2 generation did not complete')
            from fastapi.testclient import TestClient
            from newsrs.main import app
            with TestClient(app) as client:
                response = client.get(f'/api/v1/tracks/{job.id}/audio')
                if response.status_code != 200 or response.content[:4] != b'RIFF':
                    raise RuntimeError('Generated audio is not available through the application')
                length = len(response.content)
                with wave.open(io.BytesIO(response.content), 'rb') as audio:
                    frames, rate = audio.getnframes(), audio.getframerate()
            print(json.dumps({'phase':'generation_complete', 'running_progress':progress,
                              'actual_seconds':round(frames / rate, 3)}), flush=True)
            if not progress or any(current < previous for previous, current in zip(progress, progress[1:])):
                raise RuntimeError('Live NAR progress was not observed or regressed')
            print(json.dumps({'ok':True, 'engine':'yue2.cpp', 'model':'yue2-3b-q8_0', 'device':'CPU',
                              'requested_seconds':10, 'actual_seconds':round(frames / rate, 3), 'steps':4,
                              'running_progress':progress, 'audio_bytes':length,
                              'elapsed_seconds':elapsed, 'download_seconds':download_seconds,
                              'synthetic_lyric':True, 'audio_available_via_api':True}), flush=True)
        finally:
            database_engine.dispose()


if __name__ == '__main__': main()
