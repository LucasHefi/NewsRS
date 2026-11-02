"""Crash a newly created synthetic YuE2 worker to inspect real GPU recovery.

Requires an explicit flag, uses the GPU and SIGKILLs only its own test worker.
The disposable database and staging files are retained in a temporary folder.
This test is not model-license authorization. OBS is not started.
"""
import sys
if __name__ != '__main__' or sys.argv[1:] != ['--run-synthetic-gpu']:
    print('Requires explicit --run-synthetic-gpu; uses GPU and kills its own worker.', file=sys.stderr)
    raise SystemExit(2)

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.model_catalog import LICENSE_URL, REPOSITORY, REVISION
from newsrs.models import ModelLicenseAcknowledgment, MusicArtifact
from newsrs.rss_fetch import FeedResponse
from newsrs.music_runtime import selected_runtime

import select as system_select
from newsrs.music_recovery import recover_if_idle

directory = Path(tempfile.mkdtemp(prefix='newsrs-lock-crash-'))
os.environ['NEWSRS_DATA_DIR'] = str(directory)
database = directory / 'newsrs.sqlite3'
upgrade_database(database)
client = TestClient(app)
feed = client.post('/api/v1/feeds', json={'title': 'Testovaci zdroj', 'url': 'https://example.org/feed'}).json()
xml = b'<rss><channel><item><guid>test</guid><title>Testovaci zprava</title><description>Fiktivni podklad</description></item></channel></rss>'
with patch('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml, None, None, url)):
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
article = client.get('/api/v1/articles').json()[0]
assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision':'selected'}).status_code == 200
lyric = client.post('/api/v1/lyrics', json={'article_id':article['id'], 'article_revision_id':article['current_revision_id'],
    'title':'Zkusebni pisen', 'body':'[verse]\nToto je zkusebni melodie.\nDnes si jenom zpivame.\n'}).json()
lyric = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id':lyric['current']['id']}).json()
engine = create_sqlite_engine(database)
# Only this disposable DB receives the synthetic acknowledgment; it is not
# a statement about the user's choices or permission to distribute output.
with Session(engine) as session:
    session.add(ModelLicenseAcknowledgment(repository=REPOSITORY, revision=REVISION, license_id='cc-by-nc-4.0', license_url=LICENSE_URL))
    session.commit()
assert selected_runtime() is not None
queue = JobQueue(engine)
job, made = queue.enqueue('synthetic_lock_check', JobSpec(lyric['current']['id'], 'yue2', 'yue2-3b-q8_0', 45, 42, style='Czech language, melodic pop', steps=32))
assert made
env = os.environ.copy()
process = subprocess.Popen([sys.executable, '-m', 'newsrs.music_daemon'], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, start_new_session=True)

start = time.monotonic(); deadline = start + 120
saw_sync = False; saw_lock = False; observed_gpu = False; gpu_handle = None
try:
    while process.poll() is None and time.monotonic() < deadline:
        state = queue.get(job.id).status
        try:
            lock_stat = (directory / '.music-worker.lock').stat()
            expected = (lock_stat.st_dev, lock_stat.st_ino)
            todo = Path(f'/proc/{process.pid}/task/{process.pid}/children').read_text().split()
            descendants = set()
            while todo and len(descendants) < 50:
                child = todo.pop()
                if child in descendants: continue
                descendants.add(child)
                proc = Path('/proc') / child
                try:
                    todo.extend((proc / 'task' / child / 'children').read_text().split())
                    fields = (proc / 'cmdline').read_bytes().split(b'\0')
                    if b'--sync-fd' in fields: saw_sync = True
                    for descriptor in list((proc / 'fd').iterdir())[:100]:
                        try:
                            info = descriptor.stat()
                            if (info.st_dev, info.st_ino) == expected: saw_lock = True
                        except OSError: pass
                except OSError: pass
            if saw_sync and saw_lock and state == 'running':
                query = subprocess.run(['nvidia-smi', '--query-compute-apps=pid', '--format=csv,noheader,nounits'],
                    text=True, capture_output=True, timeout=5, check=True)
                gpu_pids = {line.strip() for line in query.stdout.splitlines() if line.strip().isdigit()}
                match = descendants & gpu_pids
                if match:
                    gpu_handle = os.pidfd_open(int(next(iter(match))))
                    observed_gpu = True
                    break
        except (OSError, subprocess.SubprocessError):
            pass
        time.sleep(.5)
    if not observed_gpu:
        raise RuntimeError('Did not observe the test worker actively using GPU before completion')
    print('TEST_GPU_PROCESS_AND_LOCK_OBSERVED', flush=True)
    process.kill(); process.wait(timeout=8)
    if not system_select.select([gpu_handle], [], [], 12)[0]:
        raise RuntimeError('GPU process did not exit after worker termination; retain temporary directory')
    print('TEST_GPU_PROCESS_EXITED', flush=True)
    lock_fd = os.open(directory / '.music-worker.lock', os.O_RDWR | os.O_NOFOLLOW)
    try: fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally: os.close(lock_fd)
    recovery_deadline = time.monotonic() + 50
    while time.monotonic() < recovery_deadline:
        recover_if_idle()
        result = queue.get(job.id)
        if result.status == 'interrupted': break
        time.sleep(1)
    result = queue.get(job.id)
    with Session(engine) as session:
        count = len(list(session.scalars(select(MusicArtifact).where(MusicArtifact.job_id == job.id))))
    output = {'worker_exit':process.returncode, 'observed_gpu_child': observed_gpu, 'observed_sync_fd':saw_sync,
              'observed_same_lock_inode':saw_lock, 'gpu_child_exited':True, 'lock_reacquired':True,
              'recovered_status':result.status, 'registered_artifacts':count,
              'elapsed_seconds':round(time.monotonic()-start,2)}
    print(json.dumps(output), flush=True)
    if result.status != 'interrupted' or count != 0: raise RuntimeError('Unexpected recovery state')
finally:
    if process.poll() is None:
        process.terminate()
        try: process.wait(timeout=8)
        except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=8)
    if gpu_handle is not None: os.close(gpu_handle)
    engine.dispose()
    print('Retained test-only directory: '+str(directory), file=sys.stderr, flush=True)
