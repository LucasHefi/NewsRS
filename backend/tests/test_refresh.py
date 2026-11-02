from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import Article, Feed
from newsrs.rss_fetch import FeedResponse


def test_refresh_is_transactional_deduplicated_and_preserves_provenance(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zprávy", "url": "https://example.org/feed"}).json()
    xml = b'''<rss><channel><item><guid>1</guid><title>First</title>
        <link>https://example.org/article</link></item></channel></rss>'''
    calls = []

    def fetch(url, **headers):
        calls.append(headers)
        return FeedResponse(200, xml, '"v1"', None, url)

    monkeypatch.setattr("newsrs.refresh.fetch_feed", fetch)
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").json() == {
        "added": 1, "updated": 0, "conflicts": 0, "unchanged": False}
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").json()["added"] == 0
    assert calls[-1]["etag"] == '"v1"'
    assert client.get("/api/v1/feeds").json()[0]["last_fetched_at"] is not None

    engine = create_sqlite_engine(tmp_path / "newsrs.sqlite3")
    try:
        with Session(engine) as session:
            articles = list(session.scalars(select(Article)))
            assert len(articles) == 1
            assert articles[0].feed_id == feed["id"]
            assert articles[0].url == "https://example.org/article"
    finally:
        engine.dispose()
    assert client.delete(f"/api/v1/feeds/{feed['id']}").status_code == 409

    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(304, b"", None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").json()["unchanged"] is True
    client.patch(f"/api/v1/feeds/{feed['id']}", json={"enabled": False})
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 409


def test_refresh_never_saves_cross_origin_validator_or_stale_result(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/feed"}).json()
    xml = b"<rss><channel><item><title>Test</title></item></channel></rss>"
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw:
                        FeedResponse(200, xml, '"other-server"', None, "https://other.example/feed"))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            assert session.get(Feed, feed["id"]).etag is None

        def fetch_then_pause(url, **kw):
            with Session(engine) as session:
                source = session.get(Feed, feed["id"])
                source.enabled = False
                session.commit()
            return FeedResponse(200, xml, None, None, url)

        monkeypatch.setattr("newsrs.refresh.fetch_feed", fetch_then_pause)
        assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 409
    finally:
        engine.dispose()


def test_bad_xml_is_not_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/feed"}).json()
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw:
                        FeedResponse(200, b"<!DOCTYPE rss><rss/>", None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 502
    assert client.get("/api/v1/feeds").json()[0]["last_fetched_at"] is None
