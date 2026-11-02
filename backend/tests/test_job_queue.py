from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from multiprocessing import get_context
from uuid import uuid4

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
    result_id = str(uuid4())
    done = queue.finish(first.id, leases[0].token, result_id)
    assert done.status == "succeeded" and done.result_id == result_id
    with pytest.raises(LeaseLost):
        queue.finish(first.id, leases[0].token, str(uuid4()))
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
        queue.finish(second.id, lease.token, str(uuid4()))
    assert queue.acknowledge_cancel(second.id, lease.token).status == "cancelled"
    with pytest.raises(LeaseLost):
        queue.heartbeat(second.id, lease.token)


def test_only_one_simultaneous_completion_is_accepted(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue("concurrent-finish", spec)
    lease = queue.claim()
    def finish(_):
        try:
            return queue.finish(job.id, lease.token, str(uuid4())).status
        except LeaseLost:
            return "lease_lost"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(finish, range(2))) == ["lease_lost", "succeeded"]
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
        future.finish(job.id, old_token, str(uuid4()))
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
        queue.finish(running.id, lease.token, str(uuid4()))
    assert queue.get(running.id).status == "failed" and queue.get(running.id).failure_code == "source_changed"
    assert queue.claim() is None
    assert queue.get(other.id).status == "failed" and queue.get(other.id).failure_code == "source_changed"
    with pytest.raises(JobConflict):
        queue.enqueue("new_request", spec)
