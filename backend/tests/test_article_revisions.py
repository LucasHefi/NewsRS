from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import Article, ArticleDecision, ArticleRevision
from newsrs.rss_fetch import FeedResponse


def test_changed_feed_requires_explicit_reconfirmation(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    client = TestClient(app)
    feed_id = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/feed"}).json()["id"]
    xml = b"<rss><channel><item><guid>1</guid><title>Prvni</title></item></channel></rss>"
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml, None, None, url))
    initial = client.post(f"/api/v1/feeds/{feed_id}/refresh")
    assert initial.status_code == 200 and initial.json()['changed'] == initial.json()['selections_stale'] == 0
    article_id = client.get("/api/v1/articles").json()[0]["id"]
    assert client.post(f"/api/v1/articles/{article_id}/decision", json={"decision": "selected"}).json()["decision_stale"] is False
    assert len(client.get("/api/v1/articles?decision=selected&current_only=true").json()) == 1
    xml = b"<rss><channel><item><guid>1</guid><title>Zmenena</title></item></channel></rss>"
    changed = client.post(f"/api/v1/feeds/{feed_id}/refresh")
    assert changed.status_code == 200 and changed.json()['changed'] == changed.json()['selections_stale'] == 1
    item, = client.get("/api/v1/articles").json()
    assert item["title"] == "Zmenena"
    assert item["decision"] == "selected" and item["decision_stale"] is True
    assert client.get("/api/v1/articles?decision=selected&current_only=true").json() == []
    assert client.post(f"/api/v1/articles/{article_id}/decision", json={"decision": "selected"}).json()["decision_stale"] is False
    assert len(client.get("/api/v1/articles?decision=selected&current_only=true").json()) == 1
    unchanged = client.post(f"/api/v1/feeds/{feed_id}/refresh")
    assert unchanged.status_code == 200 and unchanged.json()['updated'] == 1
    assert unchanged.json()['changed'] == unchanged.json()['selections_stale'] == 0
    history = client.get(f"/api/v1/articles/{article_id}/history").json()
    assert [item["title"] for item in history["revisions"]] == ["Prvni", "Zmenena"]
    assert [item["revision_id"] for item in history["decisions"]] == [item["id"] for item in history["revisions"]]
    assert client.get("/api/v1/articles/missing/history").status_code == 404
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            revisions = list(session.scalars(select(ArticleRevision).where(ArticleRevision.article_id == article_id)
                                             .order_by(ArticleRevision.captured_at)))
            decisions = list(session.scalars(select(ArticleDecision).where(ArticleDecision.article_id == article_id)
                                             .order_by(ArticleDecision.created_at)))
            assert [version.title for version in revisions] == ["Prvni", "Zmenena"]
            assert [item.revision_id for item in decisions] == [revision.id for revision in revisions]
            assert [item.sequence for item in decisions] == [1, 2]
            other = Article(feed_id=feed_id, identity_key="b" * 64, title="Other")
            session.add(other)
            session.flush()
            session.add(ArticleDecision(article_id=other.id, sequence=1, revision_id=revisions[0].id, decision="selected"))
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
        with engine.connect() as connection:
            connection.exec_driver_sql("VACUUM")
        assert client.get("/api/v1/articles?decision=selected&current_only=true").json()[0]["id"] == article_id
    finally:
        engine.dispose()


def test_refresh_defers_two_observations_for_same_article_and_counts_stale_selection(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zdroj', 'url': 'https://example.org/feed'}).json()
    body = b'<rss><channel><item><guid>one</guid><link>https://example.org/a</link><title>Prvni</title></item></channel></rss>'
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body, None, None, url))
    path = f"/api/v1/feeds/{feed['id']}/refresh"
    result = client.post(path).json()
    assert result['added'] == 1 and result['changed'] == result['selections_stale'] == 0
    article = client.get('/api/v1/articles').json()[0]
    client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'})
    # Two distinct incoming identifiers can resolve to the same saved article:
    # the first matches its GUID, the second matches its existing URL.
    body = b'''<rss><channel>
      <item><guid>one</guid><title>Treti</title></item>
      <item><link>https://example.org/a</link><title>Ctvrta</title></item>
      </channel></rss>'''
    result = client.post(path).json()
    assert result['updated'] == 0 and result['changed'] == result['selections_stale'] == 0
    assert result['conflicts'] == 2
    assert client.get('/api/v1/articles').json()[0]['decision_stale'] is False
    body = b'<rss><channel><item><guid>one</guid><title>Pata</title></item></channel></rss>'
    result = client.post(path).json()
    assert result['changed'] == result['selections_stale'] == 1
    body = b'<rss><channel><item><guid>one</guid><title>Sesta</title></item></channel></rss>'
    result = client.post(path).json()
    assert result['changed'] == 1 and result['selections_stale'] == 0
    assert client.get('/api/v1/articles').json()[0]['decision_stale'] is True


def test_migration_marks_unknown_historical_decisions_as_unconfirmed(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    path = tmp_path / "newsrs.sqlite3"
    engine = create_sqlite_engine(path)
    try:
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).parents[1] / "newsrs" / "migrations"))
        with engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            config.attributes["connection"] = connection
            command.upgrade(config, "0003_feed_schedule")
            now = "2026-11-02T12:00:00.000000Z"
            connection.execute(text("INSERT INTO feeds (id,url,title,enabled,created_at,updated_at) VALUES ('f','https://example.org/','Source',1,:now,:now)"), {"now": now})
            connection.execute(text("INSERT INTO articles (id,feed_id,identity_key,title,created_at,updated_at) VALUES ('a','f','a','Old',:now,:now)"), {"now": now})
            connection.execute(text("INSERT INTO article_decisions (id,article_id,decision,created_at) VALUES ('d','a','selected',:now)"), {"now": now})
        upgrade_database(path)
        with Session(engine) as session:
            assert session.scalar(select(ArticleRevision)).inferred is True
            assert session.scalar(select(ArticleDecision)).revision_id is None
        client = TestClient(app)
        assert client.get("/api/v1/articles").json()[0]["decision_stale"] is True
        assert client.get("/api/v1/articles?decision=selected&current_only=true").json() == []
        history = client.get("/api/v1/articles/a/history").json()
        assert history["revisions"][0]["inferred"] is True
        assert history["decisions"][0]["revision_id"] is None
    finally:
        engine.dispose()


def test_html_feed_text_changes_create_revision_and_require_new_selection(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed_id = client.post('/api/v1/feeds', json={'title': 'Zdroj', 'url': 'https://example.org/feed'}).json()['id']
    xml = b'<rss><channel><item><guid>one</guid><title>Title</title><description><![CDATA[<p>First</p><p>part.</p>]]></description></item></channel></rss>'
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml, None, None, url))
    assert client.post(f'/api/v1/feeds/{feed_id}/refresh').status_code == 200
    article = client.get('/api/v1/articles').json()[0]
    assert article['summary'] == 'First part.'
    assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision':'selected'}).status_code == 200
    xml = xml.replace(b'<p>part.</p>', b'<p>updated.</p>')
    assert client.post(f'/api/v1/feeds/{feed_id}/refresh').status_code == 200
    current = client.get('/api/v1/articles').json()[0]
    assert current['summary'] == 'First updated.' and current['decision_stale'] is True
    history = client.get(f"/api/v1/articles/{article['id']}/history").json()['revisions']
    assert [row['summary'] for row in history] == ['First part.', 'First updated.']
    # The confirmed, cleaned version is the exact source sent to the provider.
    assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}).status_code == 200
    prompt = client.post('/api/v1/prompts', json={'name': 'Píseň', 'instruction': 'Napiš sloku.'}).json()
    from uuid import uuid4
    import json
    from newsrs.llm_contract import ProviderResult
    requests = []
    class FakeProvider:
        async def generate(self, request):
            requests.append(request)
            return ProviderResult('Zkušební návrh', 'test-model')
    monkeypatch.setattr('newsrs.lyric_generation.make_provider', lambda _: FakeProvider())
    payload = {'request_key': str(uuid4()), 'article_id': article['id'], 'article_revision_id': current['current_revision_id'],
               'prompt_id': prompt['id'], 'prompt_revision_id': prompt['current']['id'], 'title': 'Píseň',
               'endpoint': 'http://127.0.0.1:11434', 'model': 'test-model', 'style': 'pop', 'output_limit': 100, 'timeout_seconds': 10}
    result = client.post('/api/v1/lyric-generations', json=payload)
    assert result.status_code == 200 and result.json()['status'] == 'completed'
    assert json.loads(requests[0].input.source_message)['neduveryhodna_zprava']['souhrn'] == 'First updated.'
    lyric = client.get('/api/v1/lyrics').json()[0]
    assert lyric['source']['article_revision_id'] == current['current_revision_id']
