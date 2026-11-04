#!/usr/bin/env python3
"""Cancel real synthetic YuE2 jobs through NewsRS on a disposable database.

This opt-in probe uses GPU. It does not touch the user's NewsRS data, OBS, or
any remote service. The model acknowledgement exists only in test databases.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select as sql_select
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.model_catalog import LICENSE_URL, REPOSITORY, REVISION
from newsrs.models import ModelLicenseAcknowledgment, MusicArtifact
from newsrs.rss_fetch import FeedResponse


@contextmanager
def termination_guard():
    previous = signal.getsignal(signal.SIGTERM)
    def terminate(_number, _frame):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def require(response, status=200):
    if response.status_code != status:
        raise RuntimeError(f'API response {response.status_code} instead of {status}: {response.text[:300]}')
    return response.json()


def gpu_free():
    result = subprocess.run(['nvidia-smi', '--id=0', '--query-gpu=name,memory.total,memory.free',
        '--format=csv,noheader,nounits'], capture_output=True, text=True, check=True, timeout=5)
    rows = result.stdout.strip().splitlines()
    if len(rows) != 1:
        raise RuntimeError('Unexpected GPU count')
    name, total, free = [s.strip() for s in rows[0].split(',')]
    if name != 'NVIDIA GeForce RTX 3070' or int(total) != 8192:
        raise RuntimeError('Unexpected GPU')
    return int(free)


def gpu_processes():
    result = subprocess.run(['nvidia-smi', '--id=0', '--query-compute-apps=pid,used_gpu_memory',
        '--format=csv,noheader,nounits'], capture_output=True, text=True, check=True, timeout=5)
    values = {}
    for line in result.stdout.splitlines():
        match = re.fullmatch(r'\s*(\d+)\s*,\s*(\d+)\s*', line)
        if not match:
            raise RuntimeError('Cannot verify GPU process list')
        values[int(match[1])] = int(match[2])
    return values


def descendants(pid):
    todo = [pid]; seen = set()
    while todo and len(seen) < 100:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        try:
            text = (Path('/proc') / str(current) / 'task' / str(current) / 'children').read_text()
            todo.extend(int(item) for item in text.split())
        except (OSError, ValueError):
            pass
    return seen - {pid}


def gpu_child(pid):
    found = gpu_processes()
    for child in descendants(pid):
        if child not in found:
            continue
        try:
            command = (Path('/proc') / str(child) / 'cmdline').read_bytes().split(b'\0')
            stat = (Path('/proc') / str(child) / 'stat').read_text()
            start_ticks = int(stat[stat.rfind(')') + 2:].split()[19])
        except (OSError, ValueError, IndexError):
            continue
        if command and command[0] == b'/engine/yue-synth':
            return child, start_ticks, found[child]
    return None


def current_marker(root, job, phase):
    candidates = list((root / 'music-staging').glob(f'{job}-*/worker.log'))
    if len(candidates) != 1:
        return None
    try:
        with candidates[0].open('rb') as stream:
            stream.seek(0, os.SEEK_END); size = stream.tell()
            stream.seek(max(0, size - 65536)); data = stream.read(65536)
    except OSError:
        return None
    if phase == 'semantic' and b'[NAR]' in data:
        return None
    if phase == 'nar' and (b'[NAR] Solved:' in data or b'[VAE]' in data):
        return None
    expression = (rb'(?m)^(\[AR\] Semantic [0-9]+/[0-9]+)[^\n]*\n' if phase == 'semantic'
                  else rb'(?m)^(\[NAR\] Step [1-9][0-9]?/64,)[^\n]*\n')
    found = re.findall(expression, data)
    return found[-1].decode('ascii') if found else None


def safe_stop(process, model_fd):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=5)
    if model_fd is not None:
        try:
            if not select.select([model_fd], [], [], 5)[0]:
                signal.pidfd_send_signal(model_fd, signal.SIGKILL)
        except ProcessLookupError:
            pass
        finally:
            os.close(model_fd)


def trial(phase):
    before = gpu_free()
    if before < 6200:
        raise RuntimeError('GPU needs at least 6200 MiB free; job was not launched')
    root = Path(tempfile.mkdtemp(prefix=f'newsrs-yue-cancel-{phase}-'))
    os.chmod(root, 0o700)
    print(f'Synthetic test data: {root}', file=sys.stderr, flush=True)
    os.environ['NEWSRS_DATA_DIR'] = str(root)
    os.environ['NEWSRS_MUSIC_WORKER_MODE'] = 'external'
    upgrade_database(root / 'newsrs.sqlite3')
    client = TestClient(app, client=('127.0.0.1', 12345))
    engine = create_sqlite_engine(root / 'newsrs.sqlite3')
    process = None; model_fd = None
    try:
        health = require(client.get('/api/v1/health'))
        feed = require(client.post('/api/v1/feeds', json={'title':'Fiktivní zdroj', 'url':'https://example.org/feed'}), 201)
        xml = b'<rss><channel><item><guid>synthetic</guid><title>Fiktivni zprava</title></item></channel></rss>'
        with patch('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml, None, None, url)):
            require(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
        article = require(client.get('/api/v1/articles'))[0]
        require(client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision':'selected'}))
        lyric = require(client.post('/api/v1/lyrics', json={'article_id':article['id'], 'article_revision_id':article['current_revision_id'],
            'title':'Zkušební píseň', 'body':'[verse]\nRáno se město probouzí.\nZprávy se v melodii spojí.\n'}), 201)
        lyric = require(client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id':lyric['current']['id']}))
        # This synthetic acknowledgement is confined to the disposable DB.
        with Session(engine) as session:
            session.add(ModelLicenseAcknowledgment(repository=REPOSITORY, revision=REVISION, license_id='cc-by-nc-4.0', license_url=LICENSE_URL))
            session.commit()
        request={'request_key':str(uuid4()), 'lyric_document_id':lyric['id'], 'lyric_revision_id':lyric['current']['id'],
                 'style':'Czech language, melodic pop', 'duration_seconds':45, 'steps':64, 'seed':42, 'model':'yue2-3b-q8_0'}
        job = require(client.post('/api/v1/music/jobs', json=request), 200)
        if job['status'] != 'queued' or job['worker_started'] is not False or job['worker_mode'] != 'external':
            raise RuntimeError('Unexpected initial job state')
        identifier = job['job_id']
        process = subprocess.Popen([sys.executable, '-m', 'newsrs.music_daemon'], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=os.environ.copy(), start_new_session=True)
        began = time.monotonic(); deadline = began + 240
        marker = gpu = None
        while process.poll() is None and time.monotonic() < deadline:
            marker = current_marker(root, identifier, phase)
            if marker:
                gpu = gpu_child(process.pid)
                if gpu:
                    break
            time.sleep(.1)
        if not marker or not gpu or process.poll() is not None:
            raise RuntimeError(f'Could not observe live GPU process during {phase}')
        pid, ticks, memory = gpu
        model_fd = os.pidfd_open(pid)
        # Reconfirm identity and ancestry after obtaining the non-reusable handle.
        confirmed = gpu_child(process.pid)
        if (confirmed is None or confirmed[:2] != gpu[:2] or select.select([model_fd], [], [], 0)[0]
                or not current_marker(root, identifier, phase)):
            raise RuntimeError('GPU process changed during observation')
        observed = time.monotonic()
        response = require(client.post(f'/api/v1/music/jobs/{identifier}/cancel'))
        requested = time.monotonic()
        if response['status'] != 'cancel_requested':
            raise RuntimeError(f'Unexpected response to cancellation: {response["status"]}')
        deadline = time.monotonic() + 30
        status = None
        while time.monotonic() < deadline:
            status = require(client.get(f"/api/v1/music/jobs/by-request/{request['request_key']}"))
            if status['status'] not in ('running', 'cancel_requested'):
                break
            time.sleep(.15)
        if status is None or status['status'] != 'cancelled' or status['result_id'] is not None:
            raise RuntimeError('Job did not reach cancelled without result')
        ended = time.monotonic()
        exited_at_cancelled = bool(select.select([model_fd], [], [], 0)[0])
        listed_at_cancelled = pid in gpu_processes()
        if not select.select([model_fd], [], [], 12)[0]:
            raise RuntimeError('Observed GPU process did not terminate')
        if pid in gpu_processes():
            raise RuntimeError('Observed PID remains in GPU process list')
        process.wait(timeout=15)
        if process.returncode != 0:
            raise RuntimeError('Worker did not finish normally after cancellation')
        lock = os.open(root / '.music-worker.lock', os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(lock)
        with Session(engine) as session:
            count = session.scalar(sql_select(func.count()).select_from(MusicArtifact).where(MusicArtifact.job_id == identifier))
        if count != 0 or list((root / 'music-artifacts').glob('*.wav')):
            raise RuntimeError('Cancelled job published an artifact')
        if require(client.get('/api/v1/health')) != health:
            raise RuntimeError('Backend health changed after cancellation')
        result = {'phase':phase, 'phase_marker':marker, 'gpu_pid':pid, 'gpu_start_ticks':ticks, 'gpu_memory_mib':memory,
                'observation_monotonic':observed, 'cancel_response_monotonic':requested,
                'cancelled_state_monotonic':ended, 'gpu_process_exited':True, 'gpu_pid_absent':True,
                'gpu_process_exited_at_cancelled_observation':exited_at_cancelled,
                'gpu_pid_listed_at_cancelled_observation':listed_at_cancelled,
                'worker_exit_code':process.returncode, 'lock_reacquired':True, 'artifact_count':count,
                'api_health_survived':True, 'gpu_free_before_mib':before, 'gpu_free_after_mib':gpu_free(),
                'test_data':str(root), 'elapsed_seconds':round(ended-began, 3)}
        (root / 'probe-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        return result
    finally:
        safe_stop(process, model_fd)
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-gpu', action='store_true')
    parser.add_argument('--phase', choices=['semantic','nar','both'], default='both')
    args = parser.parse_args()
    if not args.run_synthetic_gpu:
        parser.error('Explicit --run-synthetic-gpu is required')
    if sys.platform != 'linux' or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        parser.error('Linux pidfd support is required')
    phases = ('semantic','nar') if args.phase == 'both' else (args.phase,)
    with termination_guard():
        results = [trial(phase) for phase in phases]
    print(json.dumps({'ok':True,'model':'yue2-3b-q8_0','synthetic_data':True,
                      'test_acknowledgement_only':True,'trials':results},ensure_ascii=False,indent=2), flush=True)


if __name__ == '__main__':
    main()
