#!/usr/bin/env python3
"""Opt-in DEB prototype -> separate GPU worker -> synthetic WAV test.

The archive is extracted into a temporary directory, never installed. The test
uses a disposable HOME and database, with only the supplied engine/model
directories reachable through symlinks. No OBS, audio device or stream is
started. The license acknowledgment is a fixture in that disposable database,
not the operator's decision or a determination of usage rights.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


RUNNER = r'''
import hashlib, json, os, signal, sys, time, wave
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.model_catalog import LICENSE_URL, REPOSITORY, REVISION
from newsrs.models import ModelLicenseAcknowledgment
from newsrs.rss_fetch import FeedResponse
import newsrs.music_api as music_api

root = Path(os.environ['NEWSRS_DATA_DIR'])
engine = create_sqlite_engine(root / 'newsrs.sqlite3')
workers = []
original_popen = music_api.subprocess.Popen
original_launch = music_api.launch_worker
def capture(*args, **kwargs):
    process = original_popen(*args, **kwargs)
    workers.append(process)
    return process
def observed_launch():
    # Delegate to the real launcher and retain only its process handle for
    # observation and cleanup. The subprocess and worker are not simulated.
    with patch.object(music_api.subprocess, 'Popen', capture):
        return original_launch()
def interrupted(_signal, _frame):
    raise InterruptedError('Test interrupted')
previous_handlers = {s: signal.signal(s, interrupted) for s in (signal.SIGINT, signal.SIGTERM)}
try:
    with Session(engine) as session:
        session.add(ModelLicenseAcknowledgment(repository=REPOSITORY, revision=REVISION,
                    license_id='cc-by-nc-4.0', license_url=LICENSE_URL))
        session.commit()
    with TestClient(app, client=('127.0.0.1', 12345)) as client:
        def expect(response, code=200):
            if response.status_code != code:
                raise RuntimeError('API status ' + str(response.status_code))
            return response.json()
        feed = expect(client.post('/api/v1/feeds', json={'title':'Fiktivní zdroj', 'url':'https://example.org/rss'}), 201)
        xml = b'<rss><channel><item><guid>packaged-test</guid><title>Testovaci zprava</title><description>Fiktivni podklad</description></item></channel></rss>'
        with patch('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml, None, None, url)):
            expect(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
        article = expect(client.get('/api/v1/articles'))[0]
        expect(client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision':'selected'}))
        lyric = expect(client.post('/api/v1/lyrics', json={'article_id':article['id'],
                       'article_revision_id':article['current_revision_id'], 'title':'Fiktivní test',
                       'body':'[verse]\nDnes si jenom zpíváme,\nfiktivní příběh máme.\n'}), 201)
        lyric = expect(client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id':lyric['current']['id']}))
        runtime = expect(client.get('/api/v1/music/runtime'))
        if not runtime['detected'] or runtime['worker_mode'] != 'local':
            raise RuntimeError('Verified local model or local worker mode unavailable')
        long_run = os.environ.get('NEWSRS_PROBE_LONG_RUN') == '1'
        request = {'request_key':str(uuid4()), 'lyric_document_id':lyric['id'],
                   'lyric_revision_id':lyric['current']['id'], 'style':'Czech language, melodic pop',
                   'duration_seconds':45 if long_run else 10, 'steps':64 if long_run else 8, 'seed':42}
        if os.environ.get('NEWSRS_PROBE_PREVENT_EARLY_END') == '1':
            request['prevent_early_end'] = True
        start = time.monotonic()
        with patch.object(music_api, 'launch_worker', observed_launch):
            job = expect(client.post('/api/v1/music/jobs', json=request))
        if not job['created'] or not job['worker_started'] or len(workers) != 1 or workers[0].pid == os.getpid():
            raise RuntimeError('Separate worker was not started by the API')
        deadline = time.monotonic() + 180
        saw_running = False
        observed_steps = []
        while time.monotonic() < deadline:
            status = next(x for x in expect(client.get('/api/v1/music/jobs')) if x['id'] == job['job_id'])
            saw_running |= status['status'] == 'running'
            if status['status'] == 'running' and status.get('progress_stage') == 'nar_steps':
                observed_steps.append(round(status['progress'] * status['steps']))
            if status['status'] == 'succeeded':
                break
            if status['status'] in ('failed', 'cancelled', 'interrupted'):
                raise RuntimeError('Worker failed: ' + str(status['failure_code']))
            if workers[0].poll() is not None:
                raise RuntimeError('Worker exited before completing the job')
            time.sleep(.5)
        else:
            raise RuntimeError('Worker timed out')
        try:
            exit_code = workers[0].wait(timeout=15)
        except Exception:
            raise RuntimeError('Worker did not stop after completion') from None
        if exit_code != 0 or not saw_running or status['lyric_revision_id'] != lyric['current']['id']:
            raise RuntimeError('Worker status or lyric provenance did not match')
        if request.get('prevent_early_end') and status.get('prevent_early_end') is not True:
            raise RuntimeError('Length option was not preserved in the job')
        track = next(x for x in expect(client.get('/api/v1/tracks')) if x['id'] == job['job_id'])
        if track['status'] != 'draft' or not track['file_present'] or not track['source_current']:
            raise RuntimeError('Generated track is not an available current draft')
        audio = client.get(f"/api/v1/tracks/{job['job_id']}/audio")
        if audio.status_code != 200:
            raise RuntimeError('Generated audio is unavailable')
        artifact = root / 'music-artifacts' / (job['job_id'] + '.wav')
        digest = hashlib.sha256(audio.content).hexdigest()
        if digest != hashlib.sha256(artifact.read_bytes()).hexdigest():
            raise RuntimeError('Downloaded audio differs from the artifact')
        with wave.open(str(artifact), 'rb') as wav:
            details = {'frames':wav.getnframes(), 'sample_rate':wav.getframerate(),
                       'channels':wav.getnchannels(), 'sample_width':wav.getsampwidth()}
        if request.get('prevent_early_end') and abs(details['frames'] / details['sample_rate'] - request['duration_seconds']) > .1:
            raise RuntimeError('Observed audio length did not reach this test target')
        if os.environ.get('NEWSRS_PROBE_EXPECT_NAR_PROGRESS') == '1' and not observed_steps:
            raise RuntimeError('No NAR progress observed during the job')
        if observed_steps and (observed_steps != sorted(observed_steps) or any(not 1 <= step <= request['steps'] for step in observed_steps)):
            raise RuntimeError('Invalid or non-monotonic reported steps')
        print(json.dumps({'ok':True, 'api_started_separate_worker':True, 'saw_running':saw_running,
              'observed_nar_steps':observed_steps,
              'worker_exit':exit_code, 'job_status':status['status'], 'track_status':track['status'],
              'requested_duration_seconds':request['duration_seconds'], 'requested_steps':request['steps'],
              'prevent_early_end':request.get('prevent_early_end', False),
              'lyric_provenance_matches':True, 'api_audio_matches_file':True, 'sha256':digest,
              'audio_bytes':len(audio.content), 'elapsed_seconds':round(time.monotonic()-start,2), **details}), flush=True)
finally:
    for process in workers:
        if process.poll() is None:
            process.terminate()
            try: process.wait(timeout=10)
            except Exception:
                process.kill(); process.wait(timeout=10)
    engine.dispose()
    for signum, handler in previous_handlers.items(): signal.signal(signum, handler)
'''


def signature(path: Path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def main() -> int:
    if not __debug__:
        raise RuntimeError('Run without Python -O.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-gpu', action='store_true')
    parser.add_argument('--long-run', action='store_true', help='Use a 45-second, 64-step synthetic job.')
    parser.add_argument('--expect-nar-progress', action='store_true', help='Require observed NAR steps while running.')
    parser.add_argument('--prevent-early-end', action='store_true', help='Exercise the experimental semantic minimum.')
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--package-kind', choices=('prototype', 'desktop'), default='prototype')
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--engine-dir', type=Path, required=True)
    parser.add_argument('--model-dir', type=Path, required=True)
    args = parser.parse_args()
    if not args.run_synthetic_gpu:
        parser.error('The test uses the GPU; pass --run-synthetic-gpu explicitly.')
    package = args.package.resolve(strict=True)
    if not re.fullmatch('[0-9a-f]{64}', args.expected_sha256) or hashlib.sha256(package.read_bytes()).hexdigest() != args.expected_sha256:
        parser.error('Package hash does not match the expected value.')
    engine = args.engine_dir.resolve(strict=True)
    model = args.model_dir.resolve(strict=True)
    names = ['yue-synth', 'libggml.so.0', 'libggml-base.so.0', 'libggml-cpu.so.0', 'libggml-vulkan.so.0']
    files = [(engine / name).resolve(strict=True) for name in names] + [
        (model / 'YuE2-3B-Q8_0.gguf').resolve(strict=True), (model / 'YuE2-Vae-F32.gguf').resolve(strict=True)]
    before = [signature(path) for path in files]
    with tempfile.TemporaryDirectory(prefix='newsrs-deb-yue2-') as directory:
        root = Path(directory)
        unpacked, home, data = root / 'package', root / 'home', root / 'data'
        unpacked.mkdir(); home.mkdir(mode=0o700); data.mkdir(mode=0o700)
        subprocess.run(['dpkg-deb', '--extract', str(package), str(unpacked)], check=True, stdin=subprocess.DEVNULL)
        studio = home / '.local/share/localhost-recording-studio'
        (studio / 'engines/yue2.cpp').mkdir(parents=True)
        (studio / 'models/yue2-3b').mkdir(parents=True)
        (studio / 'engines/yue2.cpp/build').symlink_to(engine, target_is_directory=True)
        (studio / 'models/yue2-3b/gguf').symlink_to(model, target_is_directory=True)
        package_name = 'newsrs-desktop' if args.package_kind == 'desktop' else 'newsrs-prototype'
        vendor = unpacked / 'usr/lib' / package_name / 'python'
        launcher = unpacked / 'usr/bin' / package_name
        env = {'HOME':str(home), 'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8', 'NEWSRS_DATA_DIR':str(data),
               'PYTHONNOUSERSITE':'1', 'PYTHONDONTWRITEBYTECODE':'1', 'PYTHONPATH':str(vendor)}
        if args.long_run:
            env['NEWSRS_PROBE_LONG_RUN'] = '1'
        if args.expect_nar_progress:
            env['NEWSRS_PROBE_EXPECT_NAR_PROGRESS'] = '1'
        if args.prevent_early_end:
            env['NEWSRS_PROBE_PREVENT_EARLY_END'] = '1'
        subprocess.run([str(launcher), 'init'], env=env, stdin=subprocess.DEVNULL, check=True, stdout=subprocess.DEVNULL)
        # The runner owns and cleans up any worker it starts; no network server
        # is needed because the packaged API is driven through TestClient.
        process = subprocess.Popen(['/usr/bin/python3.14', '-s', '-c', RUNNER], env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        try:
            stdout, _ = process.communicate()
        except BaseException:
            if process.poll() is None:
                process.terminate()
                try: process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=10)
            raise
        if process.returncode != 0:
            return process.returncode
        if [signature(path) for path in files] != before:
            raise RuntimeError('Engine/model file metadata changed during the test.')
    result = json.loads(stdout)
    result.update(package_sha256=args.expected_sha256, model_engine_metadata_unchanged=True)
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
