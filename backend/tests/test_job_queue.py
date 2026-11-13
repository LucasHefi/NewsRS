from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
from multiprocessing import get_context

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobConflict, JobQueue, JobSpec, LeaseLost
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import GenerationJobEvent, utc_now
from newsrs.rss_fetch import FeedResponse


def fixture_queue(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    database = tmp_path / "newsrs.sqlite3"
    upgrade_database(database)
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/rss"}).json()
    xml = [b'<rss><channel><item><guid>1</guid><title>Zprava</title></item></channel></rss>']
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml[0], None, None, url))
    client.post(f"/api/v1/feeds/{feed['id']}/refresh")
    article = client.get("/api/v1/articles").json()[0]
    client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"})
    lyric = client.post("/api/v1/lyrics", json={"article_id": article["id"], "article_revision_id": article["current_revision_id"],
                                                "title": "Píseň", "body": "Sloka"}).json()
    lyric = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={"expected_revision_id": lyric['current']['id']}).json()
    engine = create_sqlite_engine(database)
    spec = JobSpec(lyric["current"]["id"], "acestep", "model-v1", 45, 42, max_attempts=3)
    return database, engine, JobQueue(engine), spec, client, feed, article, xml, lyric


def finish(queue, job_id, token):
    return queue.finish_artifact(job_id, token, "a" * 64, {"bytes": 400, "frames": 100, "sample_rate": 48000, "channels": 2, "sample_width": 2})


def child_claim_and_wait(database, connection):
    engine = create_sqlite_engine(database)
    lease = JobQueue(engine).claim(lease_seconds=5)
    connection.send((lease.job.id, lease.token))
    connection.recv()


def child_claim_with_worker_lock(database, connection):
    import fcntl
    import os
    fd = os.open(database.parent / '.music-worker.lock', os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        lease = JobQueue(create_sqlite_engine(database)).claim(lease_seconds=5)
        connection.send(lease.job.id)
        connection.recv()
    finally:
        os.close(fd)


def child_publish_then_wait(database, source, artifacts, connection, commit_first):
    from newsrs.music_supervisor import _publish
    engine = create_sqlite_engine(database)
    queue = JobQueue(engine)
    lease = queue.claim()
    original = queue.finish_artifact
    def stop_at_commit(*args, **kwargs):
        if commit_first:
            original(*args, **kwargs)
        connection.send(lease.job.id)
        connection.recv()
    queue.finish_artifact = stop_at_commit
    _publish(queue, lease.job.id, lease.token, source, artifacts)


@pytest.mark.skipif(__import__('sys').platform == 'win32', reason='POSIX publication and process termination')
@pytest.mark.parametrize('commit_first', [False, True])
def test_actual_publisher_crash_around_database_commit(tmp_path, monkeypatch, commit_first):
    import wave
    database, engine, queue, spec, _, *_ = fixture_queue(tmp_path, monkeypatch)
    client = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    job, _ = queue.enqueue('publication-crash', spec)
    source = tmp_path / 'synthetic.wav'
    with wave.open(str(source), 'wb') as out:
        out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b'\x01\x00\x01\x00' * 100)
    artifacts = tmp_path / 'music-artifacts'; artifacts.mkdir(mode=0o700)
    parent, child = get_context('spawn').Pipe()
    process = get_context('spawn').Process(target=child_publish_then_wait, args=(database, source, artifacts, child, commit_first))
    try:
        process.start(); child.close()
        assert parent.poll(20), 'Publisher did not reach the commit boundary'
        assert parent.recv() == job.id
        process.terminate(); process.join(10)
        assert not process.is_alive()
        final = artifacts / f'{job.id}.wav'
        assert final.read_bytes() == source.read_bytes()
        assert len(list(artifacts.glob(f'.{job.id}.*.partial'))) == 1
        future = JobQueue(engine, clock=lambda: utc_now() + timedelta(hours=1))
        if commit_first:
            assert future.recover_expired() == 0
            assert future.get(job.id).status == 'succeeded'
            assert client.get('/api/v1/tracks').json()[0]['id'] == job.id
            assert client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download').status_code == 404
        else:
            assert future.recover_expired() == 1
            assert future.get(job.id).status == 'interrupted'
            assert client.get('/api/v1/tracks').json() == []
            candidates = client.get('/api/v1/music/recovery/unregistered').json()['items']
            assert next(item for item in candidates if item['job_id'] == job.id)['file_state'] == 'candidate'
            result = client.get(f'/api/v1/music/recovery/unregistered/{job.id}/download')
            assert result.status_code == 200 and result.content == source.read_bytes()
            assert future.get(job.id).status == 'interrupted' and future.claim() is None
    finally:
        if process.is_alive(): process.kill(); process.join(10)
        parent.close(); engine.dispose()


def test_idempotency_and_atomic_concurrent_claim(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    first, created = queue.enqueue("request_123", spec)
    assert created and first.status == "queued"
    again, created = queue.enqueue("request_123", spec)
    assert not created and again.id == first.id
    with pytest.raises(JobConflict):
        queue.enqueue("request_123", JobSpec(spec.lyric_revision_id, "yue2", "different", 45, 42))
    with ThreadPoolExecutor(max_workers=2) as pool:
        leases = list(pool.map(lambda _: queue.claim(), range(2)))
    leases = [lease for lease in leases if lease is not None]
    assert len(leases) == 1 and leases[0].job.id == first.id
    assert "token=" not in repr(leases[0])
    assert queue.heartbeat(first.id, leases[0].token, progress=0.3) is False
    with pytest.raises(JobConflict):
        queue.heartbeat(first.id, leases[0].token, progress=0.2)
    done = finish(queue, first.id, leases[0].token)
    assert done.status == "succeeded" and done.result_id == first.id
    with pytest.raises(LeaseLost):
        finish(queue, first.id, leases[0].token)
    with Session(engine) as session:
        events = list(session.scalars(select(GenerationJobEvent).where(GenerationJobEvent.job_id == first.id)
                                      .order_by(GenerationJobEvent.sequence)))
        assert [event.event for event in events] == ["queued", "started", "succeeded"]


def test_cancellation_and_stale_token_fencing(tmp_path, monkeypatch):
    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    first, _ = queue.enqueue("one", spec)
    assert queue.cancel(first.id).status == "cancelled"
    assert queue.claim() is None
    second, _ = queue.enqueue("two", spec)
    lease = queue.claim()
    assert queue.cancel(second.id).status == "cancel_requested"
    assert queue.heartbeat(second.id, lease.token) is True
    with pytest.raises(JobConflict):
        finish(queue, second.id, lease.token)
    assert queue.acknowledge_cancel(second.id, lease.token).status == "cancelled"
    with pytest.raises(LeaseLost):
        queue.heartbeat(second.id, lease.token)


def test_only_one_simultaneous_completion_is_accepted(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("concurrent-finish", spec)
    lease = queue.claim()
    def do_finish(_):
        try:
            return finish(queue, job.id, lease.token).status
        except LeaseLost:
            return "lease_lost"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(do_finish, range(2))) == ["lease_lost", "succeeded"]
    again, created = queue.enqueue("concurrent-finish", spec)
    assert not created and again.status == "succeeded" and again.result_id
    with Session(engine) as session:
        events = list(session.scalars(select(GenerationJobEvent).where(GenerationJobEvent.job_id == job.id)))
        assert sum(event.event == "succeeded" for event in events) == 1


def test_crashed_process_is_interrupted_without_automatic_reexecution(tmp_path, monkeypatch):
    database, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("crash", spec)
    ctx = get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=child_claim_and_wait, args=(database, child))
    process.start(); child.close()
    assert parent.poll(10)
    claimed_id, old_token = parent.recv()
    assert claimed_id == job.id
    process.terminate(); process.join(10); parent.close()
    assert not process.is_alive()
    future = JobQueue(engine, clock=lambda: utc_now() + timedelta(seconds=6))
    assert future.recover_expired() == 1
    assert future.get(job.id).status == "interrupted"
    assert future.claim() is None
    with pytest.raises(LeaseLost):
        finish(future, job.id, old_token)
    with pytest.raises(JobConflict):
        future.cancel(job.id)
    with Session(engine) as session:
        events = list(session.scalars(select(GenerationJobEvent).where(GenerationJobEvent.job_id == job.id)
                                      .order_by(GenerationJobEvent.sequence)))
        assert [event.event for event in events] == ["queued", "started", "interrupted"]


@pytest.mark.skipif(__import__('sys').platform != 'linux', reason='Linux music recovery loop and worker lock')
def test_actual_worker_loss_is_reported_by_running_app_without_retry(tmp_path, monkeypatch):
    import time
    database, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('real-time-worker-loss', spec)
    ctx = get_context('spawn')
    parent, child = ctx.Pipe()
    process = ctx.Process(target=child_claim_with_worker_lock, args=(database, child))
    try:
        process.start(); child.close()
        assert parent.poll(15) and parent.recv() == job.id
        with TestClient(app) as client:
            before = client.get('/api/v1/music/jobs').json()
            assert next(item for item in before if item['id'] == job.id)['status'] == 'running'
            process.terminate(); process.join(10)
            assert not process.is_alive()
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                after = client.get('/api/v1/music/jobs').json()
                state = next(item for item in after if item['id'] == job.id)
                if state['status'] == 'interrupted':
                    break
                time.sleep(.2)
            assert state['status'] == 'interrupted'
            assert state['retry_job_id'] is None
            assert queue.claim() is None
    finally:
        if process.is_alive():
            process.terminate(); process.join(10)
        parent.close()
        engine.dispose()


def test_expired_cancellation_is_not_reported_as_confirmed(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("cancel-expired", spec)
    lease = queue.claim(lease_seconds=5)
    assert queue.cancel(job.id).status == "cancel_requested"
    future = JobQueue(engine, clock=lambda: utc_now() + timedelta(seconds=6))
    assert future.recover_expired() == 1
    assert future.get(job.id).status == "interrupted"
    assert future.get(job.id).failure_code == "cancel_unconfirmed"
    with pytest.raises(LeaseLost):
        future.acknowledge_cancel(job.id, lease.token)
    with pytest.raises(JobConflict):
        future.cancel(job.id)


def test_changed_source_stops_queued_and_running_jobs(tmp_path, monkeypatch):
    _, _, queue, spec, client, feed, article, xml, _ = fixture_queue(tmp_path, monkeypatch)
    queued, _ = queue.enqueue("queued", spec)
    second, _ = queue.enqueue("running", spec)
    lease = queue.claim()
    running = queue.get(lease.job.id)
    other = next(item for item in (queued, second) if item.id != running.id)
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Zmena</title></item></channel></rss>'
    client.post(f"/api/v1/feeds/{feed['id']}/refresh")
    with pytest.raises(JobConflict):
        finish(queue, running.id, lease.token)
    assert queue.get(running.id).status == "failed" and queue.get(running.id).failure_code == "source_changed"
    assert queue.claim() is None
    assert queue.get(other.id).status == "failed" and queue.get(other.id).failure_code == "source_changed"
    with pytest.raises(JobConflict):
        queue.enqueue("new_request", spec)


def test_supervisor_publishes_one_verified_artifact(tmp_path, monkeypatch):
    import hashlib
    import wave
    from pathlib import Path
    from newsrs.models import MusicArtifact
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import YueRuntime

    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("music-success", JobSpec(spec.lyric_revision_id, "yue2", "yue2-3b-q8_0", 10, 42,
                                                     style="klidný pop", steps=8))
    runtime = YueRuntime(Path("/unused"), Path("/unused"), Path("/unused"), {})
    monkeypatch.setattr("newsrs.music_supervisor.verified_files", lambda _: nullcontext({}))
    monkeypatch.setattr("newsrs.music_supervisor.verify_unchanged", lambda _: None)
    monkeypatch.setattr("newsrs.music_supervisor._gpu_free_mib", lambda: 5000)
    class Completed:
        class Process:
            def poll(self): return 0
        process = Process()
        def wait(self, _timeout): return 0
        def stop(self): pass
    def fake_start(_files, request, directory, *, worker_lock_fd):
        assert worker_lock_fd == 123
        assert request.lyrics == "Sloka" and request.style == "klidný pop"
        with wave.open(str(directory / "song.wav"), "wb") as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\x01\x00\x01\x00" * 100)
        return Completed()
    monkeypatch.setattr("newsrs.music_supervisor.start_verified", fake_start)
    outcome = run_one(queue, runtime, tmp_path, worker_lock_fd=123)
    assert outcome.status == "succeeded" and outcome.job_id == job.id and not outcome.staging_retained
    audio = tmp_path / "music-artifacts" / f"{job.id}.wav"
    assert audio.exists() and audio.stat().st_mode & 0o777 == 0o600
    with Session(engine) as session:
        artifact = session.get(MusicArtifact, job.id)
        assert artifact.job_id == job.id and artifact.frames == 100
        assert artifact.sha256 == hashlib.sha256(audio.read_bytes()).hexdigest()
    assert queue.get(job.id).result_id == job.id
    assert run_one(queue, runtime, tmp_path).status == "idle"
    assert len(list((tmp_path / "music-artifacts").glob("*.wav"))) == 1


def test_supervisor_reports_highest_nar_step_during_live_job(tmp_path, monkeypatch):
    import wave
    from pathlib import Path
    from types import SimpleNamespace
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import YueRuntime

    _, _, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('music-progress', JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 10, 42, steps=8))
    runtime = YueRuntime(Path('/unused'), Path('/unused'), Path('/unused'), {})
    monkeypatch.setattr('newsrs.music_supervisor.verified_files', lambda _: nullcontext({}))
    monkeypatch.setattr('newsrs.music_supervisor.verify_unchanged', lambda _: None)
    monkeypatch.setattr('newsrs.music_supervisor._gpu_free_mib', lambda: 5000)
    clock = iter(range(0, 1000, 4))
    monkeypatch.setattr('newsrs.music_supervisor.time', SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None))
    class Running:
        class Process:
            polls = 0
            def poll(self):
                self.polls += 1
                return None if self.polls <= 3 else 0
        process = Process()
        steps = iter([3, 2, 5])
        def nar_step(self, expected):
            assert expected == 8
            return next(self.steps)
        def wait(self, _timeout): return 0
        def stop(self): pass
    def fake_start(_files, _request, directory):
        with wave.open(str(directory / 'song.wav'), 'wb') as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b'\0' * 400)
        return Running()
    monkeypatch.setattr('newsrs.music_supervisor.start_verified', fake_start)
    observed = []
    heartbeat = queue.heartbeat
    def observe(*args, **kwargs):
        cancelled = heartbeat(*args, **kwargs)
        if kwargs.get('progress') is not None:
            row = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job.id)
            observed.append((row['progress'], row['progress_stage'], row['steps']))
        return cancelled
    monkeypatch.setattr(queue, 'heartbeat', observe)
    outcome = run_one(queue, runtime, tmp_path)
    assert outcome.status == 'succeeded'
    assert observed == [(3/8, 'nar_steps', 8), (3/8, 'nar_steps', 8), (5/8, 'nar_steps', 8)]
    done = next(item for item in client.get('/api/v1/music/jobs').json() if item['id'] == job.id)
    assert done['progress'] == 1 and done['progress_stage'] is None


@pytest.mark.parametrize('reselect',[False,True])
def test_supervisor_does_not_publish_after_source_changes(tmp_path, monkeypatch, reselect):
    import wave
    from pathlib import Path
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import YueRuntime

    _, _, queue, spec, client, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("music-source-change", JobSpec(spec.lyric_revision_id, "yue2", "yue2-3b-q8_0", 10, 42))
    runtime = YueRuntime(Path("/unused"), Path("/unused"), Path("/unused"), {})
    monkeypatch.setattr("newsrs.music_supervisor.verified_files", lambda _: nullcontext({}))
    monkeypatch.setattr("newsrs.music_supervisor.verify_unchanged", lambda _: None)
    monkeypatch.setattr("newsrs.music_supervisor._gpu_free_mib", lambda: 5000)
    class Completed:
        class Process:
            def poll(self): return 0
        process = Process()
        def wait(self, _timeout): return 0
        def stop(self): pass
    def fake_start(_files, _request, directory):
        with wave.open(str(directory / "song.wav"), "wb") as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\0" * 400)
        client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "rejected"})
        if reselect: client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"})
        return Completed()
    monkeypatch.setattr("newsrs.music_supervisor.start_verified", fake_start)
    outcome = run_one(queue, runtime, tmp_path)
    assert outcome.status == "failed" and queue.get(job.id).failure_code == "source_changed"
    assert not list((tmp_path / "music-artifacts").glob("*.wav"))
    assert outcome.staging_retained


@pytest.mark.parametrize("change", ["source", "source_reselected", "lyric"])
def test_supervisor_stops_running_process_after_input_changes(tmp_path, monkeypatch, change):
    from pathlib import Path
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import YueRuntime

    _, _, queue, spec, client, _, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("music-stop-on-source-change",
                           JobSpec(spec.lyric_revision_id, "yue2", "yue2-3b-q8_0", 10, 42))
    runtime = YueRuntime(Path("/unused"), Path("/unused"), Path("/unused"), {})
    monkeypatch.setattr("newsrs.music_supervisor.verified_files", lambda _: nullcontext({}))
    monkeypatch.setattr("newsrs.music_supervisor.verify_unchanged", lambda _: None)
    monkeypatch.setattr("newsrs.music_supervisor._gpu_free_mib", lambda: 5000)
    stopped = []

    class Live:
        class Process:
            def poll(self): return None
        process = Process()
        def nar_step(self, _steps): return None
        def stop(self):
            # A terminal database status must not precede confirmation that
            # the process stop was requested by the supervisor.
            stopped.append(queue.get(job.id).status)

    def fake_start(_files, _request, _directory):
        if change in ("source", "source_reselected"):
            assert client.post(f"/api/v1/articles/{article['id']}/decision",
                               json={"decision": "rejected"}).status_code == 200
            if change == "source_reselected":
                assert client.post(f"/api/v1/articles/{article['id']}/decision",json={"decision":"selected"}).status_code == 200
        else:
            assert client.post(f"/api/v1/lyrics/{lyric['id']}/revisions",
                               json={"expected_revision_id": lyric["current"]["id"],
                                     "title": "Změněný text", "body": "Nové znění"}).status_code == 200
        return Live()

    monkeypatch.setattr("newsrs.music_supervisor.start_verified", fake_start)
    outcome = run_one(queue, runtime, tmp_path)
    assert stopped == ["running"]
    assert outcome.status == "failed" and queue.get(job.id).failure_code == "source_changed"
    assert not list((tmp_path / "music-artifacts").glob("*.wav"))
    assert outcome.staging_retained


def test_source_change_does_not_override_explicit_cancellation(tmp_path, monkeypatch):
    _, _, queue, spec, client, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("source-change-with-cancel", spec)
    lease = queue.claim()
    assert lease is not None
    assert queue.cancel(job.id).status == "cancel_requested"
    assert client.post(f"/api/v1/articles/{article['id']}/decision",
                       json={"decision": "rejected"}).status_code == 200
    assert queue.heartbeat(job.id, lease.token) is True
    assert queue.acknowledge_cancel(job.id, lease.token).status == "cancelled"


def test_supervisor_cancellation_does_not_publish(tmp_path, monkeypatch):
    from pathlib import Path
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import YueRuntime

    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("music-cancel", JobSpec(spec.lyric_revision_id, "yue2", "yue2-3b-q8_0", 10, 42))
    runtime = YueRuntime(Path("/unused"), Path("/unused"), Path("/unused"), {})
    monkeypatch.setattr("newsrs.music_supervisor.verified_files", lambda _: nullcontext({}))
    monkeypatch.setattr("newsrs.music_supervisor.verify_unchanged", lambda _: None)
    monkeypatch.setattr("newsrs.music_supervisor._gpu_free_mib", lambda: 5000)
    stopped = []
    class Running:
        class Process:
            def poll(self): return None
        process = Process()
        def nar_step(self, _steps): return None
        def stop(self): stopped.append(True)
    def fake_start(_files, _request, _directory):
        queue.cancel(job.id)
        return Running()
    monkeypatch.setattr("newsrs.music_supervisor.start_verified", fake_start)
    outcome = run_one(queue, runtime, tmp_path)
    assert outcome.status == "cancelled" and stopped and queue.get(job.id).status == "cancelled"
    assert not list((tmp_path / "music-artifacts").glob("*.wav"))


def test_supervisor_preserves_existing_file_on_collision(tmp_path, monkeypatch):
    import wave
    from pathlib import Path
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import YueRuntime

    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("music-collision", JobSpec(spec.lyric_revision_id, "yue2", "yue2-3b-q8_0", 10, 42))
    artifacts = tmp_path / "music-artifacts"; artifacts.mkdir(mode=0o700)
    existing = artifacts / f"{job.id}.wav"; existing.write_bytes(b"preexisting file")
    runtime = YueRuntime(Path("/unused"), Path("/unused"), Path("/unused"), {})
    monkeypatch.setattr("newsrs.music_supervisor.verified_files", lambda _: nullcontext({}))
    monkeypatch.setattr("newsrs.music_supervisor.verify_unchanged", lambda _: None)
    monkeypatch.setattr("newsrs.music_supervisor._gpu_free_mib", lambda: 5000)
    class Completed:
        class Process:
            def poll(self): return 0
        process = Process()
        def wait(self, _timeout): return 0
        def stop(self): pass
    def fake_start(_files, _request, directory):
        with wave.open(str(directory / "song.wav"), "wb") as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\0" * 400)
        return Completed()
    monkeypatch.setattr("newsrs.music_supervisor.start_verified", fake_start)
    outcome = run_one(queue, runtime, tmp_path)
    assert outcome.status == "failed" and existing.read_bytes() == b"preexisting file"
    assert queue.get(job.id).result_id is None


def test_committed_artifact_is_retained_if_acknowledgement_is_lost(tmp_path, monkeypatch):
    import wave
    from pathlib import Path
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import YueRuntime

    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("music-lost-ack", JobSpec(spec.lyric_revision_id, "yue2", "yue2-3b-q8_0", 10, 42))
    runtime = YueRuntime(Path("/unused"), Path("/unused"), Path("/unused"), {})
    monkeypatch.setattr("newsrs.music_supervisor.verified_files", lambda _: nullcontext({}))
    monkeypatch.setattr("newsrs.music_supervisor.verify_unchanged", lambda _: None)
    monkeypatch.setattr("newsrs.music_supervisor._gpu_free_mib", lambda: 5000)
    class Completed:
        class Process:
            def poll(self): return 0
        process = Process()
        def wait(self, _timeout): return 0
        def stop(self): pass
    def fake_start(_files, _request, directory):
        with wave.open(str(directory / "song.wav"), "wb") as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\0" * 400)
        return Completed()
    monkeypatch.setattr("newsrs.music_supervisor.start_verified", fake_start)
    original_finish = queue.finish_artifact
    def lost_ack(*args):
        original_finish(*args)
        raise RuntimeError("simulated lost acknowledgement")
    monkeypatch.setattr(queue, "finish_artifact", lost_ack)
    outcome = run_one(queue, runtime, tmp_path)
    assert outcome.status == "succeeded" and outcome.staging_retained
    assert queue.get(job.id).result_id == job.id
    assert (tmp_path / "music-artifacts" / f"{job.id}.wav").exists()


def test_music_api_enqueues_once_and_can_cancel(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4
    _, _, queue, spec, client, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setattr("newsrs.music_api.selected_runtime", lambda: SimpleNamespace(model_id="yue2-3b-q8_0"))
    monkeypatch.setattr("newsrs.music_api.verified_files", lambda _: nullcontext({}))
    launches = []
    monkeypatch.setattr("newsrs.music_api.launch_worker", lambda: launches.append(True))
    payload = {"request_key": str(uuid4()), "lyric_document_id": lyric["id"], "lyric_revision_id": spec.lyric_revision_id,
               "style": "klidný pop", "duration_seconds": 10, "steps": 8, "seed": 42}
    assert client.post("/api/v1/music/jobs", json=payload).status_code == 409
    assert client.post('/api/v1/models/acknowledgment', json={'acknowledge': True}).status_code == 200
    response = client.post("/api/v1/music/jobs", json=payload)
    assert response.status_code == 200 and response.json()["worker_started"]
    job_id = response.json()["job_id"]
    duplicate = client.post("/api/v1/music/jobs", json=payload).json()
    assert duplicate["job_id"] == job_id and not duplicate["created"] and len(launches) == 1
    receipt=client.get('/api/v1/music/jobs/request-receipts/'+payload['request_key'])
    assert receipt.status_code==200 and receipt.json()['request_key']==payload['request_key'] and receipt.json()['job']['id']==job_id
    assert 'no-store' in receipt.headers['cache-control']
    assert client.get('/api/v1/music/jobs/request-receipts/'+str(uuid4())).status_code==404
    assert client.get('/api/v1/music/jobs/request-receipts/not-an-id').status_code==422
    assert client.post("/api/v1/music/jobs", json={**payload, "steps": 9}).status_code == 409
    assert client.get("/api/v1/music/jobs").json()[0]["title"] == "Píseň"
    assert client.post(f"/api/v1/music/jobs/{job_id}/cancel").json()["status"] == "cancelled"
    assert client.post("/api/v1/music/worker/start").json() == {"started": False}
    assert queue.get(job_id).status == "cancelled"


def test_music_api_requires_approved_text_before_runtime_check(tmp_path, monkeypatch):
    from uuid import uuid4
    _, _, _, spec, client, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    response = client.post(f"/api/v1/lyrics/{lyric['id']}/revisions", json={"expected_revision_id": spec.lyric_revision_id,
        "title": "Návrh", "body": "Nová sloka"}).json()
    monkeypatch.setattr("newsrs.music_api.verified_files", lambda _: pytest.fail("Runtime should not be read"))
    payload = {"request_key": str(uuid4()), "lyric_document_id": lyric["id"], "lyric_revision_id": response["current"]["id"],
               "duration_seconds": 10, "steps": 8, "seed": 42}
    assert client.post("/api/v1/music/jobs", json=payload).status_code == 409


def test_tracks_playback_ranges_and_integrity(tmp_path, monkeypatch):
    import hashlib
    import os
    import wave
    _, _, queue, spec, client, _, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("track-test", JobSpec(spec.lyric_revision_id, "yue2", "yue2-3b-q8_0", 10, 42))
    assert client.get('/api/v1/music/jobs/by-request/track-test').json()['actual_duration_seconds'] is None
    lease = queue.claim()
    directory = tmp_path / "music-artifacts"; directory.mkdir(mode=0o700)
    audio = directory / f"{job.id}.wav"
    with wave.open(str(audio), "wb") as out:
        out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\x01\0\x01\0" * 100)
    audio.chmod(0o600)
    raw = audio.read_bytes()
    queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                          {"bytes": len(raw), "frames": 100, "sample_rate": 48000, "channels": 2, "sample_width": 2})
    tracks = client.get("/api/v1/tracks").json()
    assert len(tracks) == 1 and tracks[0]["title"] == "Píseň" and tracks[0]["status"] == "draft"
    # The requested ten seconds may differ from the generated WAV length.
    assert tracks[0]["duration_seconds"] == pytest.approx(100 / 48000)
    assert tracks[0]["requested_duration_seconds"] == 10
    job_view = client.get('/api/v1/music/jobs/by-request/track-test').json()
    assert job_view['duration_seconds'] == 10
    assert job_view['actual_duration_seconds'] == pytest.approx(100 / 48000)
    assert client.get('/api/v1/music/jobs').json()[0]['actual_duration_seconds'] == pytest.approx(100 / 48000)
    assert tracks[0]["source_current"] and tracks[0]["lyric_current"]
    client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "rejected"})
    client.post(f"/api/v1/lyrics/{lyric['id']}/revisions", json={"expected_revision_id": spec.lyric_revision_id,
        "title": "Píseň", "body": "Nové znění"})
    tracks = client.get("/api/v1/tracks").json()
    assert not tracks[0]["source_current"] and not tracks[0]["lyric_current"]
    url = f"/api/v1/tracks/{job.id}/audio"
    whole = client.get(url)
    assert whole.status_code == 200 and whole.content == raw and whole.headers["accept-ranges"] == "bytes"
    download = client.get(f'/api/v1/tracks/{job.id}/download')
    assert download.status_code == 200 and download.content == raw
    assert download.headers['content-disposition'] == f'attachment; filename="newsrs-{job.id}.wav"'
    part = client.get(url, headers={"Range": "bytes=1-9"})
    assert part.status_code == 206 and part.content == raw[1:10]
    assert part.headers["content-range"] == f"bytes 1-9/{len(raw)}"
    assert client.get(url, headers={"Range": "bytes=-5"}).content == raw[-5:]
    assert client.get(url, headers={"Range": "bytes=0-1", "If-Range": '"wrong"'}).content == raw
    assert client.get(url, headers={"Range": "bytes=9999-"}).status_code == 416
    assert client.head(url).status_code == 200 and client.head(url).headers["content-length"] == str(len(raw))
    audio.write_bytes(raw[:-1] + b"\x02")
    assert client.get(url).status_code == 409
    assert client.get(f'/api/v1/tracks/{job.id}/download').status_code == 409
    audio.unlink(); audio.symlink_to(tmp_path / "newsrs.sqlite3")
    assert client.get(url).status_code == 409
    audio.unlink()
    assert client.get(url).status_code == 404


def test_track_stream_closes_descriptor_on_disconnect(tmp_path):
    import asyncio
    import os
    from newsrs.tracks import FdResponse
    source = tmp_path / "audio"; source.write_bytes(b"data")
    fd = os.open(source, os.O_RDONLY)
    response = FdResponse(fd, 0, 4, status_code=200, headers={"Content-Length": "4"})
    async def send(_message):
        raise OSError("client disconnected")
    async def receive():
        return {"type": "http.request"}
    with pytest.raises(Exception):
        asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send))
    with pytest.raises(OSError):
        os.fstat(fd)


def test_recovery_waits_for_worker_lock_before_marking_expired(tmp_path, monkeypatch):
    import fcntl
    import os
    from newsrs.models import GenerationJob
    from newsrs.music_recovery import recover_if_idle

    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("recovery-lock", spec)
    lease = queue.claim()
    with Session(engine) as session:
        record = session.get(GenerationJob, job.id)
        record.lease_until = utc_now() - timedelta(seconds=1)
        session.commit()
    fd = os.open(tmp_path / ".music-worker.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert recover_if_idle() == 0 and queue.get(job.id).status == "running"
        fcntl.flock(fd, fcntl.LOCK_UN)
        assert recover_if_idle() == 1 and queue.get(job.id).status == "interrupted"
        with pytest.raises(LeaseLost):
            queue.heartbeat(job.id, lease.token)
    finally:
        os.close(fd)


def test_track_decisions_require_current_source_and_verified_audio(tmp_path, monkeypatch):
    import hashlib
    import wave
    _, _, queue, spec, client, feed, article, xml, _ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("decision-test", spec)
    lease = queue.claim()
    folder = tmp_path / "music-artifacts"; folder.mkdir(mode=0o700)
    audio = folder / f"{job.id}.wav"
    with wave.open(str(audio), "wb") as out:
        out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\1\0\1\0" * 100)
    raw = audio.read_bytes()
    queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                          {"bytes": len(raw), "frames": 100, "sample_rate": 48000, "channels": 2, "sample_width": 2})
    url = f"/api/v1/tracks/{job.id}/decisions"
    response = client.post(url, json={"decision": "approved", "expected_sequence": 0})
    assert response.status_code == 201 and response.json()["sequence"] == 1
    assert client.get("/api/v1/tracks").json()[0]["status"] == "approved"
    assert client.post(url, json={"decision": "rejected", "expected_sequence": 0}).status_code == 409
    assert client.post(url, json={"decision": "rejected", "expected_sequence": 1}).status_code == 201
    assert [item["decision"] for item in client.get(url).json()] == ["rejected", "approved"]
    audio.write_bytes(raw[:-1] + b"\2")
    assert client.post(url, json={"decision": "approved", "expected_sequence": 2}).status_code == 409
    audio.write_bytes(raw)
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Zmena</title></item></channel></rss>'
    client.post(f"/api/v1/feeds/{feed['id']}/refresh")
    assert client.post(url, json={"decision": "approved", "expected_sequence": 2}).status_code == 409
    assert client.post(url, json={"decision": "draft", "expected_sequence": 2}).status_code == 201
    assert client.get("/api/v1/tracks").json()[0]["decision_sequence"] == 3
    assert client.get(f"/api/v1/tracks/{article['id']}/decisions").status_code == 404
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.post(url, json={"decision": "rejected", "expected_sequence": 3}).status_code, range(2)))
    assert sorted(results) == [201, 409]


def test_dashboard_uses_actual_active_and_waiting_jobs(tmp_path, monkeypatch):
    _, _, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    assert client.get('/api/v1/music/jobs/active').json() == {'active': [], 'waiting': 0}
    first, _ = queue.enqueue('dashboard-one', spec)
    queue.enqueue('dashboard-two', spec)
    lease = queue.claim()
    assert lease.job.id == first.id
    response = client.get('/api/v1/music/jobs/active')
    assert response.headers['cache-control'] == 'private, no-store'
    status = response.json()
    assert status['waiting'] == 1 and len(status['active']) == 1
    assert status['active'][0]['id'] == first.id and status['active'][0]['engine'] == spec.engine
    assert status['active'][0]['progress'] is None
    queue.cancel(first.id)
    assert client.get('/api/v1/music/jobs/active').json()['active'][0]['status'] == 'cancel_requested'


def test_cancellation_is_not_acknowledged_when_sandbox_exit_cannot_be_confirmed(tmp_path, monkeypatch):
    from pathlib import Path
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import WorkerError, YueRuntime

    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('cancel-unconfirmed-sandbox',
                           JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 10, 42))
    monkeypatch.setattr('newsrs.music_supervisor.verified_files', lambda _: nullcontext({}))
    monkeypatch.setattr('newsrs.music_supervisor.verify_unchanged', lambda _: None)
    monkeypatch.setattr('newsrs.music_supervisor._gpu_free_mib', lambda: 5000)
    class StillUnknown:
        class Process:
            def poll(self): return None
        process = Process()
        def nar_step(self, _steps): return None
        def stop(self): raise WorkerError('Cannot confirm sandbox exit')
    def fake_start(_files, _request, _directory):
        assert queue.cancel(job.id).status == 'cancel_requested'
        return StillUnknown()
    monkeypatch.setattr('newsrs.music_supervisor.start_verified', fake_start)
    with pytest.raises(WorkerError):
        run_one(queue, YueRuntime(Path('/unused'), Path('/unused'), Path('/unused'), {}), tmp_path)
    assert queue.get(job.id).status == 'cancel_requested'
    assert not list((tmp_path / 'music-artifacts').glob('*.wav'))


def test_unidentified_sandbox_cannot_report_a_confirmed_cancellation(tmp_path, monkeypatch):
    from datetime import timedelta
    from pathlib import Path
    from newsrs.music_supervisor import run_one
    from newsrs.yue_worker import SandboxExitUnconfirmed, YueRuntime

    _, _, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('cancel-unconfirmed-start',
                           JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 10, 42))
    monkeypatch.setattr('newsrs.music_supervisor.verified_files', lambda _: nullcontext({}))
    monkeypatch.setattr('newsrs.music_supervisor.verify_unchanged', lambda _: None)
    monkeypatch.setattr('newsrs.music_supervisor._gpu_free_mib', lambda: 5000)
    def cannot_identify(_files, _request, _directory):
        assert queue.cancel(job.id).status == 'cancel_requested'
        raise SandboxExitUnconfirmed('sandbox identity unavailable')
    monkeypatch.setattr('newsrs.music_supervisor.start_verified', cannot_identify)
    outcome = run_one(queue, YueRuntime(Path('/unused'), Path('/unused'), Path('/unused'), {}), tmp_path)
    assert outcome.status == 'unknown' and outcome.staging_retained
    assert queue.get(job.id).status == 'cancel_requested'
    now = queue.clock()
    monkeypatch.setattr(queue, 'clock', lambda: now + timedelta(seconds=31))
    assert queue.recover_expired() == 1
    assert queue.get(job.id).status == 'interrupted'
    assert queue.get(job.id).failure_code == 'cancel_unconfirmed'
    assert not list((tmp_path / 'music-artifacts').glob('*.wav'))
