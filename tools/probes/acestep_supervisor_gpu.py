#!/usr/bin/env python3
"""Exercise the experimental ACE-Step supervisor on disposable synthetic data."""
import argparse
from datetime import timedelta
import fcntl
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import select
import signal
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from newsrs.acestep_worker import AceRuntime, MODEL_ID
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import utc_now
from newsrs.music_supervisor import run_one
from newsrs.rss_fetch import FeedResponse
from newsrs.yue_worker import inspect_wav


def run_locked(queue, root, upstream):
    fd = os.open(Path(root)/'.music-worker.lock', os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return run_one(queue, AceRuntime(Path(upstream)), Path(root), timeout_seconds=600, worker_lock_fd=fd)
    finally:
        os.close(fd)


def run_child(root, upstream, connection):
    engine = create_sqlite_engine(Path(root)/'newsrs.sqlite3')
    try:
        result = run_locked(JobQueue(engine),root,upstream)
        connection.send({'status':result.status, 'job_id':result.job_id})
    except Exception as error:
        connection.send({'error':type(error).__name__})
    finally:
        engine.dispose(); connection.close()


def own_driver(root_pid):
    """Find the driver only if its live ancestry leads to our own worker."""
    parents = {}
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal(): continue
        try:
            raw = (entry/'stat').read_text(); fields = raw[raw.rfind(')')+2:].split()
            parents[int(entry.name)] = int(fields[1])
        except (OSError, ValueError, IndexError): continue
    for pid in parents:
        cursor = pid; seen = set()
        while cursor in parents and cursor not in seen and cursor != root_pid:
            seen.add(cursor); cursor = parents[cursor]
        if cursor != root_pid or pid == root_pid: continue
        try:
            if b'/newsrs-driver.py\0' in (Path('/proc')/str(pid)/'cmdline').read_bytes(): return pid
        except OSError: pass
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-gpu', action='store_true')
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--test-cancellation', action='store_true')
    parser.add_argument('--test-parent-crash', action='store_true')
    parser.add_argument('--observe-phases', action='store_true', help='Observe named phases of a longer synthetic generation.')
    args = parser.parse_args()
    if not args.run_synthetic_gpu or not args.upstream.is_absolute():
        parser.error('Specify --run-synthetic-gpu and the absolute operator-provided upstream path.')
    if args.test_cancellation and args.test_parent_crash:
        parser.error('Choose one failure scenario.')
    if args.observe_phases and (args.test_cancellation or args.test_parent_crash):
        parser.error('Phase observation and interruption tests require separate runs.')
    with tempfile.TemporaryDirectory(prefix='newsrs-ace-supervisor-') as tmp, patch.dict(os.environ, {'NEWSRS_DATA_DIR':tmp}):
        root = Path(tmp); database = root / 'newsrs.sqlite3'; upgrade_database(database)
        client = TestClient(app)
        def expect(response, status=200):
            if response.status_code != status: raise RuntimeError('Fixture HTTP status '+str(response.status_code))
            return response.json()
        feed = expect(client.post('/api/v1/feeds', json={'title':'Fiktivní','url':'https://example.org/feed'}), 201)
        xml = b'<rss><channel><item><guid>ace-test</guid><title>Testovaci zprava</title></item></channel></rss>'
        with patch('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200,xml,None,None,url)):
            expect(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
        article = expect(client.get('/api/v1/articles'))[0]
        expect(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'selected'}))
        lyric = expect(client.post('/api/v1/lyrics',json={'article_id':article['id'],
            'article_revision_id':article['current_revision_id'], 'title':'Fiktivní píseň',
            'body':'[Verse]\nRáno se město probouzí\nnový den oknem prochází\n'}),201)
        lyric = expect(client.post(f"/api/v1/lyrics/{lyric['id']}/approval",json={'expected_revision_id':lyric['current']['id']}))
        engine = create_sqlite_engine(database)
        try:
            queue = JobQueue(engine)
            job, created = queue.enqueue(str(uuid4()),JobSpec(lyric['current']['id'],'acestep',MODEL_ID,
                45 if args.test_cancellation or args.test_parent_crash or args.observe_phases else 10,42,style='Czech language, melodic pop, clear vocal, piano',
                steps=64 if args.test_cancellation or args.test_parent_crash else 32 if args.observe_phases else 8))
            if not created: raise RuntimeError('Fixture job already exists')
            started = time.monotonic()
            if args.test_cancellation or args.test_parent_crash:
                ctx = multiprocessing.get_context('spawn'); parent, child = ctx.Pipe(duplex=False)
                worker = ctx.Process(target=run_child,args=(str(root),str(args.upstream),child)); worker.start(); child.close()
                pidfd = None
                try:
                    deadline = time.monotonic()+180
                    while time.monotonic() < deadline:
                        if not worker.is_alive(): raise RuntimeError('Worker finished before cancellation')
                        logs = list((root/'music-staging').glob(f'{job.id}-*/worker.log'))
                        marker = bool(logs and b'DiT diffusion via PyTorch (cuda)' in logs[0].read_bytes())
                        pid = own_driver(worker.pid) if marker else None
                        if pid is not None:
                            try: pidfd = os.pidfd_open(pid)
                            except ProcessLookupError: continue
                            if own_driver(worker.pid) == pid and not select.select([pidfd],[],[],0)[0]: break
                            os.close(pidfd); pidfd = None
                        time.sleep(.1)
                    else: raise RuntimeError('Active diffusion was not observed')
                    before = time.monotonic()
                    if args.test_parent_crash:
                        worker.kill(); worker.join(timeout=10)
                        if worker.is_alive() or worker.exitcode != -signal.SIGKILL:
                            raise RuntimeError('Synthetic parent did not exit as expected')
                        if not select.select([pidfd],[],[],30)[0]:
                            raise RuntimeError('Driver survived the synthetic parent crash')
                        lock_fd = os.open(root/'.music-worker.lock',os.O_RDWR|os.O_NOFOLLOW)
                        try:
                            lock_deadline = time.monotonic()+15
                            while True:
                                try: fcntl.flock(lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB); break
                                except BlockingIOError:
                                    if time.monotonic() > lock_deadline: raise RuntimeError('Worker lock did not clear')
                                    time.sleep(.1)
                        finally: os.close(lock_fd)
                        recovery = JobQueue(engine,clock=lambda:utc_now()+timedelta(hours=1))
                        if recovery.recover_expired() != 1 or queue.get(job.id).status != 'interrupted':
                            raise RuntimeError('Expired synthetic job was not recovered as interrupted')
                        if (root/'music-artifacts'/f'{job.id}.wav').exists(): raise RuntimeError('Interrupted job published a WAV')
                        print(json.dumps({'ok':True,'synthetic_data':True,'parent_killed':True,
                            'diffusion_marker_seen':True,'own_driver_exited':True,'worker_lock_released':True,
                            'recovery_clock_advanced_by_seconds':3600,'job_status':'interrupted','audio_published':False,
                            'seconds_to_exit_and_unlock':round(time.monotonic()-before,2),'temporary_data':True},indent=2))
                        return
                    if queue.cancel(job.id).status != 'cancel_requested': raise RuntimeError('Cancellation not accepted')
                    if not parent.poll(40): raise RuntimeError('Worker did not report cancellation')
                    outcome = parent.recv(); worker.join(timeout=10)
                    if worker.is_alive() or worker.exitcode != 0 or outcome != {'status':'cancelled','job_id':job.id}:
                        raise RuntimeError('Unexpected cancellation outcome: '+str(outcome))
                    if not select.select([pidfd],[],[],0)[0] or queue.get(job.id).status != 'cancelled':
                        raise RuntimeError('Driver exit or cancellation was not confirmed')
                    if (root/'music-artifacts'/f'{job.id}.wav').exists(): raise RuntimeError('Cancelled job published a WAV')
                    print(json.dumps({'ok':True,'synthetic_data':True,'job_status':'cancelled',
                        'diffusion_marker_seen':True,'own_driver_exited':True,'audio_published':False,
                        'seconds_to_stop':round(time.monotonic()-before,2),'temporary_data':True},indent=2))
                    return
                finally:
                    if worker.is_alive(): worker.kill(); worker.join(timeout=10)
                    if pidfd is not None:
                        if not select.select([pidfd],[],[],5)[0]:
                            try: signal.pidfd_send_signal(pidfd,signal.SIGKILL)
                            except ProcessLookupError: pass
                        os.close(pidfd)
                    parent.close()
            phases=[]
            if args.observe_phases:
                ctx=multiprocessing.get_context('spawn');parent,child=ctx.Pipe(duplex=False)
                worker=ctx.Process(target=run_child,args=(str(root),str(args.upstream),child));worker.start();child.close()
                try:
                    deadline=time.monotonic()+240
                    while worker.is_alive() and time.monotonic()<deadline:
                        response=client.get('/api/v1/music/jobs/active')
                        if response.status_code!=200:raise RuntimeError('Active job API unavailable')
                        active=next((item for item in response.json()['active'] if item['id']==job.id),None)
                        if active and active['progress_stage']:
                            if active['progress'] is not None:raise RuntimeError('ACE-Step estimate was exposed as completion')
                            if not phases or phases[-1]!=active['progress_stage']:phases.append(active['progress_stage'])
                        time.sleep(.25)
                    if worker.is_alive():raise RuntimeError('Synthetic phase observation timed out')
                    if worker.exitcode!=0 or not parent.poll(2):raise RuntimeError('Worker did not report completion')
                    outcome_data=parent.recv()
                    if 'ace_generating' not in phases:raise RuntimeError('Generation phase was not observed')
                    from types import SimpleNamespace
                    outcome=SimpleNamespace(**outcome_data)
                finally:
                    if worker.is_alive():worker.kill();worker.join(timeout=10)
                    parent.close()
            else:
                outcome = run_locked(queue,root,args.upstream)
            if outcome.status != 'succeeded' or outcome.job_id != job.id:
                logs = list((root/'music-staging').glob('*/worker.log'))
                if logs: print(logs[0].read_text(errors='replace')[-5000:],file=__import__('sys').stderr)
                raise RuntimeError('Synthetic supervisor job failed: '+outcome.status)
            saved = queue.get(job.id)
            audio = root/'music-artifacts'/f'{job.id}.wav'
            info = inspect_wav(audio)
            if saved.status != 'succeeded' or saved.result_id != job.id or list((root/'music-staging').iterdir()):
                raise RuntimeError('Publication or cleanup mismatch')
            print(json.dumps({'ok':True,'synthetic_data':True,'queue_engine':saved.engine,'job_status':saved.status,
                'audio_sha256':hashlib.sha256(audio.read_bytes()).hexdigest(),'elapsed_seconds':round(time.monotonic()-started,2),
                'temporary_data':True,'user_license_acknowledgment':False,'observed_api_phases':phases,
                'percent_completion_exposed':False,**info},indent=2))
        finally:
            engine.dispose();client.close()

if __name__ == '__main__': main()
