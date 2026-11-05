from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from newsrs import music_watch
from newsrs.job_queue import JobSpec
from test_job_queue import fixture_queue


def test_unsupported_system_reports_unavailable_and_does_not_queue(tmp_path, monkeypatch):
    from newsrs import music_api
    from sqlalchemy import text
    _, engine, _, spec, client, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setattr(music_api, 'sys', SimpleNamespace(platform='win32'))
    try:
        assert client.get('/api/v1/music/runtime').json()['generation_available'] is False
        payload = {'request_key': str(uuid4()), 'lyric_document_id': lyric['id'],
                   'lyric_revision_id': spec.lyric_revision_id, 'duration_seconds': 10,
                   'steps': 8, 'seed': 42, 'style': 'test'}
        assert client.post('/api/v1/music/jobs', json=payload).status_code == 501
        assert client.post('/api/v1/music/worker/start').status_code == 501
        with engine.connect() as connection:
            assert connection.execute(text('SELECT count(*) FROM generation_jobs')).scalar_one() == 0
    finally:
        engine.dispose()


def test_external_mode_enqueues_without_spawning_and_rejects_invalid_mode(tmp_path, monkeypatch):
    _, engine, queue, spec, client, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
        monkeypatch.setattr('newsrs.music_api.selected_runtime', lambda: SimpleNamespace(model_id='yue2-3b-q8_0'))
        monkeypatch.setattr('newsrs.music_api.verified_files', lambda _: nullcontext({}))
        monkeypatch.setattr('newsrs.music_api.launch_worker', lambda: pytest.fail('external mode must not launch'))
        assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code == 200
        payload = {'request_key': str(uuid4()), 'lyric_document_id': lyric['id'], 'lyric_revision_id': spec.lyric_revision_id,
                   'duration_seconds': 10, 'steps': 8, 'seed': 42, 'style': 'test'}
        monkeypatch.setattr('newsrs.vst3_flatpak.in_flatpak', lambda: False)
        status = client.get('/api/v1/music/runtime').json()
        assert status['worker_mode'] == 'external' and status['running_in_flatpak'] is False
        monkeypatch.setattr('newsrs.vst3_flatpak.in_flatpak', lambda: True)
        assert client.get('/api/v1/music/runtime').json()['running_in_flatpak'] is True
        monkeypatch.setattr('newsrs.vst3_flatpak.in_flatpak', lambda: False)
        result = client.post('/api/v1/music/jobs', json=payload)
        assert result.status_code == 200 and result.json()['worker_mode'] == 'external'
        assert result.json()['created'] and not result.json()['worker_started']
        assert queue.get(result.json()['job_id']).status == 'queued'
        assert client.post('/api/v1/music/worker/start').status_code == 409
        assert not client.post('/api/v1/music/jobs', json=payload).json()['created']
        monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'typo')
        assert client.get('/api/v1/music/runtime').status_code == 503
        assert client.post('/api/v1/music/jobs', json={**payload, 'request_key': str(uuid4())}).status_code == 503
        assert len(client.get('/api/v1/music/jobs').json()) == 1
    finally:
        engine.dispose()


def test_pending_detects_queued_or_expired_but_does_not_create_database(tmp_path, monkeypatch):
    absent = tmp_path / 'missing.sqlite3'
    with pytest.raises(Exception): music_watch.pending(absent)
    assert not absent.exists()
    database, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        assert not music_watch.pending(database)
        job, _ = queue.enqueue('watch-pending', JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 10, 42))
        assert music_watch.pending(database)
        lease = queue.claim()
        assert lease.job.id == job.id and not music_watch.pending(database)
        from sqlalchemy import text
        with engine.begin() as conn:
            expired = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec='microseconds').replace('+00:00', 'Z')
            conn.execute(text('UPDATE generation_jobs SET lease_until=:expired WHERE id=:id'), {'expired': expired, 'id': job.id})
        assert music_watch.pending(database)
    finally:
        engine.dispose()


class StopAfterWait:
    def __init__(self, count): self.calls = []; self.count = count
    def is_set(self): return len(self.calls) >= self.count
    def wait(self, seconds): self.calls.append(seconds); return self.is_set()


def test_watch_is_idle_without_jobs_and_backs_off_failed_worker(tmp_path, monkeypatch):
    launches = []
    monkeypatch.setattr(music_watch, 'pending', lambda _: False)
    monkeypatch.setattr(music_watch.subprocess, 'Popen', lambda *a, **kw: pytest.fail('idle watcher must not launch'))
    idle = StopAfterWait(1); music_watch.watch(tmp_path, idle, 2)
    assert idle.calls == [2]

    monkeypatch.setattr(music_watch, 'pending', lambda _: True)
    def launch(*args, **kwargs):
        launches.append((args, kwargs))
        return SimpleNamespace(poll=lambda: 2, wait=lambda timeout=None: 2)
    monkeypatch.setattr(music_watch.subprocess, 'Popen', launch)
    stopped = StopAfterWait(2); music_watch.watch(tmp_path, stopped, 2)
    assert stopped.calls == [2, 4] and len(launches) == 2
    assert launches[0][0][0][1:] == ['-m', 'newsrs.music_daemon', '--parent-pid', str(os.getpid())]
    assert launches[0][1]['env']['NEWSRS_DATA_DIR'] == str(tmp_path)


def test_stop_terminates_active_worker_without_retry(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(music_watch, 'pending', lambda _: True)
    class Child:
        code = None
        terminated = False
        def poll(self): return self.code
        def terminate(self): self.terminated = True; self.code = -15
        def wait(self, timeout=None): return self.code
    child = Child(); calls = []
    def launch(*args, **kwargs): calls.append(1); return child
    monkeypatch.setattr(music_watch.subprocess, 'Popen', launch)
    stop = StopAfterWait(1)
    music_watch.watch(tmp_path, stop, 1)
    assert child.terminated and len(calls) == 1 and not capsys.readouterr().err


def test_one_watcher_per_private_data_directory_and_graceful_stop(tmp_path, monkeypatch):
    database, engine, *_ = fixture_queue(tmp_path, monkeypatch)
    backend = Path(__file__).resolve().parents[1]
    env = os.environ.copy(); env.update(NEWSRS_DATA_DIR=str(database.parent), PYTHONPATH=str(backend))
    command = [sys.executable, '-m', 'newsrs.music_watch', '--run', '--poll-seconds', '1']
    watcher = subprocess.Popen(command, cwd=backend, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        import fcntl
        from newsrs.music_watch_status import observe
        lock_path = tmp_path / '.music-watch.lock'
        for _ in range(100):
            if watcher.poll() is not None: pytest.fail('watcher stopped prematurely')
            if lock_path.exists():
                with lock_path.open('r') as lock:
                    try: fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError: break
                    else: fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
            time.sleep(.05)
        else: pytest.fail('watcher lock not acquired')
        for _ in range(100):
            if observe(tmp_path)['state'] == 'recent': break
            time.sleep(.05)
        else: pytest.fail('watcher did not publish a recent status')
        assert observe(tmp_path)['phase'] == 'waiting'
        duplicate = subprocess.run(command, cwd=backend, env=env, capture_output=True, timeout=10)
        assert duplicate.returncode == 2
        watcher.terminate(); assert watcher.wait(timeout=10) == 0
        assert observe(tmp_path)['state'] == 'offline'
    finally:
        if watcher.poll() is None: watcher.kill(); watcher.wait(timeout=10)
        if watcher.stderr: watcher.stderr.close()
        engine.dispose()


def test_watcher_rejects_unsafe_directory_and_symlink_lock(tmp_path, monkeypatch):
    database, engine, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(database.parent))
    monkeypatch.setattr(sys, 'argv', ['music_watch', '--run'])
    try:
        tmp_path.chmod(0o755)
        assert music_watch.main() == 2
        tmp_path.chmod(0o700)
        victim = tmp_path / 'victim'; victim.write_text('unchanged')
        (tmp_path / '.music-watch.lock').symlink_to(victim)
        with pytest.raises(OSError): music_watch.main()
        assert victim.read_text() == 'unchanged'
    finally:
        tmp_path.chmod(0o700)
        engine.dispose()


def test_short_status_lock_does_not_prevent_watcher_start(tmp_path, monkeypatch):
    import fcntl
    from newsrs.music_watch_status import observe
    database, engine, *_ = fixture_queue(tmp_path, monkeypatch)
    backend = Path(__file__).resolve().parents[1]
    env = os.environ.copy(); env.update(NEWSRS_DATA_DIR=str(database.parent), PYTHONPATH=str(backend))
    path = tmp_path / '.music-watch.lock'
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    command = [sys.executable, '-m', 'newsrs.music_watch', '--run', '--poll-seconds', '1']
    watcher = subprocess.Popen(command, cwd=backend, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        time.sleep(.08)
        fcntl.flock(fd, fcntl.LOCK_UN)
        for _ in range(100):
            if watcher.poll() is not None: pytest.fail('watcher rejected a short-lived lock')
            if observe(tmp_path)['state'] == 'recent': break
            time.sleep(.05)
        else: pytest.fail('watcher did not start after lock release')
        watcher.terminate(); assert watcher.wait(timeout=10) == 0
    finally:
        os.close(fd)
        if watcher.poll() is None: watcher.kill(); watcher.wait(timeout=10)
        if watcher.stderr: watcher.stderr.close()
        engine.dispose()


@pytest.mark.skipif(not sys.platform.startswith('linux') or not hasattr(os, 'pidfd_open'), reason='Linux pidfd required')
def test_crashed_watcher_stops_its_waiting_worker_without_losing_queue(tmp_path, monkeypatch):
    import fcntl
    import select
    from newsrs.music_watch_status import observe

    database, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    job, _ = queue.enqueue('watcher-crash-fixture', JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 10, 42))
    lock = os.open(tmp_path / '.music-worker.lock', os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX)
    backend = Path(__file__).resolve().parents[1]
    env = os.environ.copy(); env.update(NEWSRS_DATA_DIR=str(database.parent), PYTHONPATH=str(backend))
    watcher = subprocess.Popen([sys.executable, '-m', 'newsrs.music_watch', '--run', '--poll-seconds', '1'],
                               cwd=backend, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE)
    pidfd = None
    last_observation = None
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if watcher.poll() is not None:
                pytest.fail('watcher stopped prematurely')
            children = (Path('/proc') / str(watcher.pid) / 'task' / str(watcher.pid) / 'children').read_text().split()
            if len(children) == 1:
                pid = int(children[0]); proc = Path('/proc') / str(pid)
                try:
                    args = (proc / 'cmdline').read_bytes().split(b'\0')
                    state = (proc / 'wchan').read_text().strip()
                    last_observation = (args, state)
                    if b'newsrs.music_daemon' in args and b'--parent-pid' in args and 'lock' in state:
                        pidfd = os.pidfd_open(pid)
                        break
                except (FileNotFoundError, ProcessLookupError):
                    pass
            time.sleep(.05)
        else:
            pytest.fail(f'watcher did not launch the locked test worker: {last_observation!r}')
        assert observe(tmp_path)['state'] == 'recent'
        watcher.kill(); watcher.wait(timeout=10)
        assert select.select([pidfd], [], [], 10)[0], 'worker survived watcher crash'
        assert observe(tmp_path)['state'] == 'offline'
        assert client.get('/api/v1/music/runtime').json()['external_worker']['state'] == 'offline'
        assert queue.get(job.id).status == 'queued'
        assert client.get('/api/v1/music/jobs/next').json()['job']['id'] == job.id
    finally:
        if watcher.poll() is None: watcher.kill(); watcher.wait(timeout=10)
        if pidfd is not None: os.close(pidfd)
        fcntl.flock(lock, fcntl.LOCK_UN); os.close(lock)
        if watcher.stderr: watcher.stderr.close()
        engine.dispose()
