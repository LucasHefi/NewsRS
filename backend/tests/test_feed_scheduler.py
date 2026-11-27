from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.feed_scheduler import claim_due, finish_claim, run_one
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import Feed, utc_now
from newsrs.rss_fetch import FetchError, FeedResponse
import newsrs.feed_scheduler as scheduler


def setup_feed(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/feed"}).json()
    assert feed["refresh_interval_minutes"] == 10
    assert feed["next_refresh_at"] is not None
    assert client.patch(f"/api/v1/feeds/{feed['id']}", json={"refresh_interval_minutes": 1}).status_code == 422
    response = client.patch(f"/api/v1/feeds/{feed['id']}", json={"refresh_interval_minutes": 5})
    assert response.status_code == 200
    assert response.json()["next_refresh_at"] is not None
    return path, client, feed["id"]



def test_new_default_and_existing_manual_survive_reopen(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            manual = Feed(title="Původní ruční", url="https://example.org/manual", enabled=True,
                          refresh_interval_minutes=None, next_refresh_at=None)
            session.add(manual)
            session.commit()
            manual_id = manual.id
        with TestClient(app) as client:
            created = client.post("/api/v1/feeds", json={"title": "Nový", "url": "https://example.org/new"})
            assert created.status_code == 201
            new = created.json()
            assert new["refresh_interval_minutes"] == 10
            assert new["next_refresh_at"] is not None
        upgrade_database(path)
        with TestClient(app) as client:
            feeds = {feed["id"]: feed for feed in client.get("/api/v1/feeds").json()}
            assert feeds[manual_id]["refresh_interval_minutes"] is None
            assert feeds[manual_id]["next_refresh_at"] is None
            assert feeds[new["id"]]["refresh_interval_minutes"] == 10
            assert feeds[new["id"]]["next_refresh_at"] == new["next_refresh_at"]
            assert client.patch(f"/api/v1/feeds/{new['id']}", json={"refresh_interval_minutes": None}).json()["next_refresh_at"] is None
    finally:
        engine.dispose()


def test_overlong_feed_records_actionable_error_without_importing_articles(tmp_path, monkeypatch):
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    current = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)
    body = ('<rss><channel>' + ''.join(
        f'<item><guid>{i}</guid><title>Zprava {i}</title></item>' for i in range(1001))
        + '</channel></rss>').encode()
    monkeypatch.setattr('newsrs.refresh.fetch_feed',
                        lambda url, **_headers: FeedResponse(200, body, '"new"', None, url))
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = current
            session.commit()
        assert run_one(path, clock=lambda: current) is True
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert 'více než 1000 různých položek' in feed.last_refresh_error
            assert feed.refresh_failures == 1
            assert feed.next_refresh_at == current + timedelta(minutes=5)
            assert feed.etag is None
        assert client.get('/api/v1/articles').json() == []
    finally:
        engine.dispose()


def test_retry_backoff_is_persistent_and_success_resets_it(tmp_path, monkeypatch):
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    current = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = current
            session.commit()

        def fail(*_args, **_kwargs):
            raise FetchError("Zdroj je dočasně nedostupný.")

        monkeypatch.setattr("newsrs.refresh.fetch_feed", fail)
        assert run_one(path, clock=lambda: current) is True
        with Session(engine) as session:
            source = session.get(Feed, feed_id)
            assert source.refresh_failures == 1
            assert source.next_refresh_at == current + timedelta(minutes=5)
            assert source.last_refresh_error == "Zdroj je dočasně nedostupný."
            assert source.refresh_lease_token is None
        assert run_one(path, clock=lambda: current) is False
        current += timedelta(minutes=5)
        assert run_one(path, clock=lambda: current) is True
        with Session(engine) as session:
            source = session.get(Feed, feed_id)
            assert source.refresh_failures == 2
            assert source.next_refresh_at == current + timedelta(minutes=10)
        current += timedelta(minutes=10)
        monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw:
                            FeedResponse(200, b"<rss><channel><item><title>OK</title></item></channel></rss>", None, None, url))
        assert run_one(path, clock=lambda: current) is True
        with Session(engine) as session:
            source = session.get(Feed, feed_id)
            assert source.refresh_failures == 0
            assert source.last_refresh_error is None
            assert source.last_fetched_at is not None
            assert source.next_refresh_at == source.last_fetched_at + timedelta(minutes=5)
        assert client.patch(f"/api/v1/feeds/{feed_id}", json={"refresh_interval_minutes": None}).json()["next_refresh_at"] is None
    finally:
        engine.dispose()


def test_scheduled_failure_does_not_overwrite_newer_manual_success(tmp_path, monkeypatch):
    from newsrs.refresh import refresh_feed
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    current = utc_now()
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = current
            session.commit()
        def older_failure(url, **kwargs):
            monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw:
                                FeedResponse(200, b'<rss><channel/></rss>', None, None, url))
            with Session(engine) as session:
                assert refresh_feed(feed_id, session).unchanged is False
            raise FetchError('Stará chyba plánovače.')
        monkeypatch.setattr('newsrs.refresh.fetch_feed', older_failure)
        assert run_one(path, clock=lambda: current) is True
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert feed.last_fetched_at is not None and feed.last_refresh_error is None
            assert feed.refresh_failures == 0 and feed.refresh_lease_token is None
            assert feed.next_refresh_at == feed.last_fetched_at + timedelta(minutes=5)
        assert client.get('/api/v1/feeds').json()[0]['last_refresh_error'] is None
    finally:
        engine.dispose()


def test_only_one_lease_is_granted_and_expired_or_revoked_claim_cannot_finish(tmp_path, monkeypatch):
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    now = utc_now()
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = now
            session.commit()
        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(lambda _: claim_due(engine, now), range(2)))
        active = [claim for claim in claims if claim is not None]
        assert len(active) == 1
        old_token = active[0][1]
        newer = claim_due(engine, now + timedelta(seconds=91))
        assert newer is not None and newer[1] != old_token
        finish_claim(engine, feed_id, old_token, now + timedelta(seconds=92), "Stará chyba")
        with Session(engine) as session:
            assert session.get(Feed, feed_id).refresh_lease_token == newer[1]
        assert client.patch(f"/api/v1/feeds/{feed_id}", json={"enabled": False}).status_code == 200
        finish_claim(engine, feed_id, newer[1], now + timedelta(seconds=93), "Stará chyba")
        with Session(engine) as session:
            source = session.get(Feed, feed_id)
            assert source.refresh_lease_token is None
            assert source.last_refresh_error is None
            assert source.next_refresh_at is None
    finally:
        engine.dispose()


@pytest.mark.parametrize('old_request_fails', [False, True])
def test_expired_claim_without_replacement_records_timeout_and_backs_off(tmp_path, monkeypatch, old_request_fails):
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    current = utc_now()
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = current
            session.commit()

        def slow_fetch(url, **_kwargs):
            nonlocal current
            current += timedelta(seconds=scheduler.LEASE_SECONDS)
            if old_request_fails:
                raise FetchError('Opožděná chyba.')
            return FeedResponse(200, b'<rss><channel><item><title>Opozdena zprava</title></item></channel></rss>', None, None, url)

        monkeypatch.setattr('newsrs.refresh.fetch_feed', slow_fetch)
        assert run_one(path, clock=lambda: current)
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert feed.refresh_lease_token is None
            assert 'časový limit' in feed.last_refresh_error and 'Opožděná chyba' not in feed.last_refresh_error
            assert feed.last_fetched_at is None and feed.refresh_failures == 1
            assert feed.next_refresh_at == current + timedelta(minutes=5)
        assert client.get('/api/v1/articles').json() == []
        assert not run_one(path, clock=lambda: current)
        current += timedelta(minutes=5)
        monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **_kwargs:
                            FeedResponse(200, b'<rss><channel><item><title>Nova zprava</title></item></channel></rss>', None, None, url))
        assert run_one(path, clock=lambda: current)
        assert client.get('/api/v1/articles').json()[0]['title'] == 'Nova zprava'
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert feed.refresh_lease_token is None
            assert feed.refresh_failures == 0 and feed.last_refresh_error is None
    finally:
        engine.dispose()


def test_lease_expiring_during_batch_rolls_back_articles_and_validators(tmp_path, monkeypatch):
    import newsrs.refresh as refresh
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    current = utc_now()
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = current
            session.commit()
        monkeypatch.setattr(refresh, 'fetch_feed', lambda url, **_kwargs:
                            FeedResponse(200, b'<rss><channel><item><title>Zprava</title></item></channel></rss>',
                                         '"new"', None, url))
        original = refresh.ensure_current_revision
        def expire_during_write(*args, **kwargs):
            nonlocal current
            result = original(*args, **kwargs)
            current += timedelta(seconds=scheduler.LEASE_SECONDS)
            return result
        monkeypatch.setattr(refresh, 'ensure_current_revision', expire_during_write)
        assert run_one(path, clock=lambda: current)
        assert client.get('/api/v1/articles').json() == []
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert feed.etag is None and feed.last_fetched_at is None
            assert feed.refresh_lease_token is None and feed.refresh_failures == 1
            assert 'časový limit' in feed.last_refresh_error
            assert feed.next_refresh_at == current + timedelta(minutes=5)
        monkeypatch.setattr(refresh, 'ensure_current_revision', original)
        current += timedelta(minutes=5)
        assert run_one(path, clock=lambda: current)
        assert client.get('/api/v1/articles').json()[0]['title'] == 'Zprava'
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert feed.etag == '"new"' and feed.refresh_failures == 0
    finally:
        engine.dispose()


@pytest.mark.parametrize('old_request_fails', [False, True])
def test_replaced_claim_cannot_write_observations_or_failure(tmp_path, monkeypatch, old_request_fails):
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    now = utc_now()
    replacement = []
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = now
            session.commit()

        def slow_fetch(url, **_kwargs):
            replacement.append(claim_due(engine, now + timedelta(seconds=91)))
            assert replacement[0] is not None
            if old_request_fails:
                raise FetchError('Zastaralá chyba.')
            return FeedResponse(200, b'<rss><channel><item><title>Stara zprava</title></item></channel></rss>', None, None, url)

        monkeypatch.setattr('newsrs.refresh.fetch_feed', slow_fetch)
        assert run_one(path, clock=lambda: now) is True
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert feed.refresh_lease_token == replacement[0][1]
            assert feed.last_refresh_error is None
            assert feed.last_fetched_at is None
            assert feed.refresh_failures == 0
        assert client.get('/api/v1/articles').json() == []

        from newsrs.refresh import refresh_feed_with_lease
        monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **_kwargs:
                            FeedResponse(200, b'<rss><channel><item><title>Nova zprava</title></item></channel></rss>', None, None, url))
        with Session(engine) as session:
            assert refresh_feed_with_lease(feed_id, session, replacement[0][1]).added == 1
        assert client.get('/api/v1/articles').json()[0]['title'] == 'Nova zprava'
    finally:
        engine.dispose()


def test_expired_claim_preserves_newer_source_edit(tmp_path, monkeypatch):
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    now = utc_now()
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = now
            session.commit()
        claim = claim_due(engine, now)
        assert claim is not None
        assert client.patch(f'/api/v1/feeds/{feed_id}', json={'title': 'Nový název'}).status_code == 200
        with Session(engine) as session:
            updated = session.get(Feed, feed_id)
            expected_schedule = updated.next_refresh_at
            assert updated.updated_at != claim[2]
        finish_claim(engine, feed_id, claim[1], now + timedelta(seconds=91), 'Stará chyba', expected_version=claim[2])
        with Session(engine) as session:
            updated = session.get(Feed, feed_id)
            assert updated.title == 'Nový název' and updated.last_refresh_error is None
            assert updated.refresh_failures == 0 and updated.next_refresh_at == expected_schedule
    finally:
        engine.dispose()


def test_expired_feed_does_not_block_other_due_feed(tmp_path, monkeypatch):
    path, client, slow_id = setup_feed(tmp_path, monkeypatch)
    other = client.post('/api/v1/feeds', json={'title': 'Druhý', 'url': 'https://example.org/other'}).json()
    assert client.patch(f"/api/v1/feeds/{other['id']}", json={'refresh_interval_minutes': 5}).status_code == 200
    engine = create_sqlite_engine(path)
    current = utc_now()
    try:
        with Session(engine) as session:
            session.get(Feed, slow_id).next_refresh_at = current - timedelta(seconds=1)
            session.get(Feed, other['id']).next_refresh_at = current
            session.commit()

        def fetch(url, **_kwargs):
            nonlocal current
            if url.endswith('/feed'):
                current += timedelta(seconds=scheduler.LEASE_SECONDS)
            return FeedResponse(200, b'<rss><channel><item><title>Aktualni</title></item></channel></rss>', None, None, url)

        monkeypatch.setattr('newsrs.refresh.fetch_feed', fetch)
        assert run_one(path, clock=lambda: current)
        assert run_one(path, clock=lambda: current)
        with Session(engine) as session:
            assert session.get(Feed, slow_id).refresh_failures == 1
            assert session.get(Feed, other['id']).last_fetched_at is not None
        articles = client.get('/api/v1/articles').json()
        assert len(articles) == 1 and articles[0]['feed_id'] == other['id']
    finally:
        engine.dispose()


def test_application_lifespan_restarts_scheduler_without_repeating_completed_refresh(tmp_path, monkeypatch):
    path, _client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    completed = threading.Event()
    checked = threading.Event()
    fetched = []
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = utc_now() - timedelta(seconds=1)
            session.commit()
        def fetch(url, **kwargs):
            fetched.append(url)
            return FeedResponse(200, b"<rss><channel><item><title>Planned</title></item></channel></rss>", None, None, url)

        monkeypatch.setattr("newsrs.refresh.fetch_feed", fetch)
        original_run = scheduler.run_one

        def notify_check(*args, **kwargs):
            result = original_run(*args, **kwargs)
            checked.set()
            return result

        monkeypatch.setattr(scheduler, "run_one", notify_check)
        original_finish = scheduler.finish_claim

        def notify_finish(*args, **kwargs):
            original_finish(*args, **kwargs)
            completed.set()

        monkeypatch.setattr(scheduler, "finish_claim", notify_finish)
        with TestClient(app) as client:
            assert completed.wait(5), "Scheduler did not complete its due task"
            assert client.get("/api/v1/articles").json()[0]["title"] == "Planned"
        checked.clear()
        with TestClient(app) as restarted:
            assert checked.wait(5), "Restarted scheduler did not check for due sources"
            assert [item["title"] for item in restarted.get("/api/v1/articles").json()] == ["Planned"]
            assert len(fetched) == 1
        with Session(engine) as session:
            assert session.get(Feed, feed_id).refresh_lease_token is None
    finally:
        engine.dispose()


def test_scheduled_conflict_survives_a_following_network_failure(tmp_path, monkeypatch):
    path, client, feed_id = setup_feed(tmp_path, monkeypatch)
    engine = create_sqlite_engine(path)
    initial = b'''<rss><channel>
        <item><guid>one</guid><title>Prvni</title><link>https://example.org/1</link></item>
        <item><guid>two</guid><title>Druha</title><link>https://example.org/2</link></item>
        </channel></rss>'''
    collision = b'''<rss><channel><item><guid>one</guid><title>Nejasna</title>
        <link>https://example.org/2</link></item></channel></rss>'''
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, initial, '"v1"', None, url))
    assert client.post(f'/api/v1/feeds/{feed_id}/refresh').json()['added'] == 2
    now = utc_now()
    try:
        with Session(engine) as session:
            session.get(Feed, feed_id).next_refresh_at = now
            session.commit()
        monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, collision, '"v2"', None, url))
        assert run_one(path, clock=lambda: now)
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert feed.last_refresh_conflicts == 1 and feed.last_refresh_error is None
            assert feed.etag is None and feed.last_modified is None
            feed.next_refresh_at = now
            session.commit()
        def fail(*_args, **_kwargs):
            raise FetchError('Zdroj je dočasně nedostupný.')
        monkeypatch.setattr('newsrs.refresh.fetch_feed', fail)
        assert run_one(path, clock=lambda: now)
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            assert feed.last_refresh_conflicts == 1
            assert feed.last_refresh_error == 'Zdroj je dočasně nedostupný.'
            assert feed.refresh_failures == 1
    finally:
        engine.dispose()
