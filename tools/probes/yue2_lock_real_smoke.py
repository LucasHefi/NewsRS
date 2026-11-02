"""Real YuE2 lock-handoff smoke test with a disposable, synthetic database.

Requires an explicit flag and uses the GPU; no OBS is started. Test data is
retained in a temporary folder. This is not model-license authorization.
"""
import sys
if __name__ != '__main__' or sys.argv[1:] != ['--run-synthetic-gpu']:
    print('Requires explicit --run-synthetic-gpu; uses GPU and test-only data.', file=sys.stderr)
    raise SystemExit(2)

import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
import wave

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

directory = Path(tempfile.mkdtemp(prefix='newsrs-lock-real-'))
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
job, made = queue.enqueue('synthetic_lock_check', JobSpec(lyric['current']['id'], 'yue2', 'yue2-3b-q8_0', 10, 42, style='Czech language, melodic pop', steps=8))
assert made
env = os.environ.copy()
process = subprocess.Popen([sys.executable, '-m', 'newsrs.music_daemon'], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, start_new_session=True)
start = time.monotonic(); deadline = start + 150
saw_running = False; saw_sync = False; matched_inode = False; scanned_pids = set(); denied_pids = set()
try:
    while process.poll() is None and time.monotonic() < deadline:
        state = queue.get(job.id).status
        saw_running |= state == 'running'
        try:
            lock_stat = (directory / '.music-worker.lock').stat()
            expected = (lock_stat.st_dev, lock_stat.st_ino)
            children = Path(f'/proc/{process.pid}/task/{process.pid}/children').read_text().split()
            pending = list(children); seen = set()
            while pending and len(seen) < 50:
                child = pending.pop()
                if child in seen: continue
                seen.add(child)
                proc = Path('/proc') / child
                try:
                    pending.extend((proc / 'task' / child / 'children').read_text().split())
                    fields = (proc / 'cmdline').read_bytes().split(b'\0')
                    if b'--sync-fd' in fields: saw_sync = True
                    descriptors = list((proc / 'fd').iterdir())
                    scanned_pids.add(child)
                    for descriptor in descriptors[:100]:
                        try:
                            info = descriptor.stat()
                            if (info.st_dev, info.st_ino) == expected: matched_inode = True
                        except OSError: pass
                except PermissionError:
                    denied_pids.add(child)
                except OSError:
                    pass
        except OSError:
            pass
        time.sleep(.2)
    if process.poll() is None:
        process.terminate()
        try: process.wait(timeout=8)
        except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=8)
        raise RuntimeError('Worker timed out; termination requested')
    stderr = process.stderr.read().decode('utf-8', 'replace')
    if process.returncode != 0: raise RuntimeError('Worker failed: '+stderr[:400])
    result = queue.get(job.id)
    if result.status != 'succeeded': raise RuntimeError(f'Unexpected job status: {result.status}, {result.failure_code}')
    path = directory / 'music-artifacts' / f'{job.id}.wav'
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with wave.open(str(path), 'rb') as audio:
        metadata = {'channels':audio.getnchannels(), 'sample_rate':audio.getframerate(), 'sample_width':audio.getsampwidth(), 'frames':audio.getnframes()}
    with Session(engine) as session:
        artifact = session.scalar(select(MusicArtifact).where(MusicArtifact.job_id == job.id))
        assert artifact and artifact.sha256 == digest and artifact.size_bytes == path.stat().st_size
    lock_fd = os.open(directory / '.music-worker.lock', os.O_RDWR | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally: os.close(lock_fd)
    print(json.dumps({'status':result.status,'worker_exit':process.returncode,'elapsed_seconds':round(time.monotonic()-start,2),
        'saw_running':saw_running,'saw_sync_fd':saw_sync,'same_lock_inode':matched_inode,'descendant_processes_inspected':len(scanned_pids),'descendants_access_denied':len(denied_pids),'artifact_verified':True,
        'sha256':digest,'bytes':path.stat().st_size, **metadata}, ensure_ascii=False), flush=True)
    if not (saw_running and saw_sync and matched_inode): raise RuntimeError('Did not observe expected active lock handoff')
finally:
    if process.poll() is None:
        process.terminate()
        try: process.wait(timeout=8)
        except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=8)
    engine.dispose()
    print('Test-only directory: ' + str(directory), file=sys.stderr, flush=True)
