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
    def fake_start(_files, request, directory):
        assert request.lyrics == "Sloka" and request.style == "klidný pop"
        with wave.open(str(directory / "song.wav"), "wb") as out:
            out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\x01\x00\x01\x00" * 100)
        return Completed()
    monkeypatch.setattr("newsrs.music_supervisor.start_verified", fake_start)
    outcome = run_one(queue, runtime, tmp_path)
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


def test_supervisor_does_not_publish_after_source_changes(tmp_path, monkeypatch):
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
        return Completed()
    monkeypatch.setattr("newsrs.music_supervisor.start_verified", fake_start)
    outcome = run_one(queue, runtime, tmp_path)
    assert outcome.status == "failed" and queue.get(job.id).failure_code == "source_changed"
    assert not list((tmp_path / "music-artifacts").glob("*.wav"))
    assert outcome.staging_retained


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
