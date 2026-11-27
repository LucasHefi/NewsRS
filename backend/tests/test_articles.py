from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import Article, ArticleDecision, Feed


def test_manual_selection_is_persistent_and_keeps_history(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            feed = Feed(title="Zdroj", url="https://example.org/feed")
            session.add(feed)
            session.flush()
            article = Article(feed_id=feed.id, identity_key="a" * 64, title="Zpráva", url="https://example.org/a")
            session.add(article)
            session.commit()
            article_id = article.id
        client = TestClient(app)
        original, = client.get("/api/v1/articles").json()
        assert original["feed_title"] == "Zdroj"
        assert original["decision"] is None
        assert client.post(f"/api/v1/articles/{article_id}/decision", json={"decision": "selected"}).json()["decision"] == "selected"
        assert len(client.get("/api/v1/articles?decision=selected").json()) == 1
        assert client.post(f"/api/v1/articles/{article_id}/decision", json={"decision": "selected"}).status_code == 200
        assert client.post(f"/api/v1/articles/{article_id}/decision", json={"decision": "deferred"}).status_code == 200
        assert client.get("/api/v1/articles").json()[0]["decision"] == "deferred"
        assert client.get("/api/v1/articles?decision=selected").json() == []
        assert client.post(f"/api/v1/articles/{article_id}/decision", json={"decision": "unknown"}).status_code == 422
        assert client.post("/api/v1/articles/not-found/decision", json={"decision": "selected"}).status_code == 404
        assert client.post(f"/api/v1/articles/{article_id}/decision", json={"decision": "rejected"},
                           headers={"Origin": "https://attacker.example"}).status_code == 403
        with Session(engine) as session:
            history = list(session.scalars(select(ArticleDecision).where(ArticleDecision.article_id == article_id)
                                           .order_by(ArticleDecision.created_at)))
            assert [item.decision for item in history] == ["selected", "deferred"]
    finally:
        engine.dispose()


def test_search_filters_paging_and_atomic_bulk_selection(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            feed = Feed(title="Český zdroj", url="https://example.org/rss")
            session.add(feed)
            session.flush()
            articles = [Article(feed_id=feed.id, identity_key=str(n) * 64, title=title)
                        for n, title in enumerate(("ŽLUTÝ déšť", "Test 100%", "Test jiný"), 1)]
            session.add_all(articles)
            session.commit()
            ids = [article.id for article in articles]
        client = TestClient(app)
        assert [item["id"] for item in client.get("/api/v1/articles", params={"q": "žlutý"}).json()] == [ids[0]]
        assert [item["id"] for item in client.get("/api/v1/articles", params={"q": "100%"}).json()] == [ids[1]]
        assert len(client.get("/api/v1/articles", params={"q": "český"}).json()) == 3
        assert len(client.get("/api/v1/articles", params={"decision": "unreviewed"}).json()) == 3
        assert len(client.get("/api/v1/articles", params={"limit": 1, "offset": 2}).json()) == 1
        invalid = client.post("/api/v1/articles/decisions", json={"article_ids": [ids[0], "missing"], "decision": "selected"})
        assert invalid.status_code == 404
        assert client.get("/api/v1/articles?decision=selected").json() == []
        result = client.post("/api/v1/articles/decisions", json={"article_ids": [ids[0], ids[1], ids[1]], "decision": "selected"})
        assert result.json() == {"changed": 2}
        assert len(client.get("/api/v1/articles?decision=selected").json()) == 2
        assert len(client.get("/api/v1/articles?decision=unreviewed").json()) == 1
        assert client.post("/api/v1/articles/decisions", json={"article_ids": ids[:2], "decision": "selected"}).json() == {"changed": 0}
        with Session(engine) as session:
            assert len(list(session.scalars(select(ArticleDecision)))) == 2
    finally:
        engine.dispose()


def test_selected_article_filter_rechecks_current_revision(tmp_path, monkeypatch):
    from test_job_queue import fixture_queue

    _, engine, _, _, client, feed, article, xml, _ = fixture_queue(tmp_path, monkeypatch)
    params = {"article_id": article["id"], "decision": "selected", "current_only": "true"}
    try:
        selected = client.get("/api/v1/articles", params=params).json()
        assert len(selected) == 1 and selected[0]["current_revision_id"] == article["current_revision_id"]
        assert client.get("/api/v1/articles", params={**params, "article_id": "missing"}).json() == []
        xml[0] = b'<rss><channel><item><guid>1</guid><title>Zmenena zprava</title></item></channel></rss>'
        assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
        assert client.get("/api/v1/articles", params=params).json() == []
        updated = client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"}).json()
        assert updated["current_revision_id"] != article["current_revision_id"]
        assert client.get("/api/v1/articles", params=params).json()[0]["current_revision_id"] == updated["current_revision_id"]
        assert client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "rejected"}).status_code == 200
        assert client.get("/api/v1/articles", params=params).json() == []
    finally:
        engine.dispose()


def test_manual_decisions_reject_unseen_revisions_atomically(tmp_path, monkeypatch):
    from test_job_queue import fixture_queue

    _, engine, _, _, client, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    try:
        xml[0] = b'<rss><channel><item><guid>1</guid><title>Prvni</title></item><item><guid>2</guid><title>Druha</title></item></channel></rss>'
        assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
        viewed = {item['title']: item for item in client.get('/api/v1/articles').json()}
        first, second = viewed['Prvni'], viewed['Druha']
        revisions = {item['id']: item['current_revision_id'] for item in (first, second)}
        before = {item['id']: client.get(f"/api/v1/articles/{item['id']}/history").json()['decisions'] for item in (first, second)}
        xml[0] = b'<rss><channel><item><guid>1</guid><title>Prvni</title></item><item><guid>2</guid><title>Upravena</title></item></channel></rss>'
        assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200

        single = client.post(f"/api/v1/articles/{second['id']}/decision", json={
            'decision': 'selected', 'expected_revision_id': second['current_revision_id']})
        assert single.status_code == 409
        bulk = client.post('/api/v1/articles/decisions', json={
            'article_ids': [first['id'], second['id']], 'decision': 'rejected', 'expected_revisions': revisions})
        assert bulk.status_code == 409
        for item in (first, second):
            assert client.get(f"/api/v1/articles/{item['id']}/history").json()['decisions'] == before[item['id']]
        assert client.post('/api/v1/articles/decisions', json={
            'article_ids': [first['id'], second['id']], 'decision': 'rejected',
            'expected_revisions': {first['id']: first['current_revision_id']}}).status_code == 422
        current = {item['id']: item['current_revision_id'] for item in client.get('/api/v1/articles').json()}
        assert client.post('/api/v1/articles/decisions', json={
            'article_ids': list(revisions), 'decision': 'rejected', 'expected_revisions': current}).json() == {'changed': 2}
    finally:
        engine.dispose()


def test_stale_decisions_do_not_overwrite_another_client_and_bulk_is_atomic(tmp_path, monkeypatch):
    from test_job_queue import fixture_queue

    _, engine, _, _, client, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    try:
        xml[0] = b'<rss><channel><item><guid>1</guid><title>Prvni</title></item><item><guid>2</guid><title>Druha</title></item></channel></rss>'
        assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
        viewed = {item['title']: item for item in client.get('/api/v1/articles').json()}
        first, second = viewed['Prvni'], viewed['Druha']
        revisions = {item['id']: item['current_revision_id'] for item in (first, second)}
        sequences = {item['id']: item['decision_sequence'] for item in (first, second)}
        other = client.post(f"/api/v1/articles/{second['id']}/decision", json={'decision': 'rejected'})
        assert other.status_code == 200
        assert other.json()['decision_sequence'] == sequences[second['id']] + 1
        stale = client.post(f"/api/v1/articles/{second['id']}/decision", json={
            'decision': 'selected', 'expected_revision_id': second['current_revision_id'],
            'expected_decision_sequence': sequences[second['id']]})
        assert stale.status_code == 409
        bulk = client.post('/api/v1/articles/decisions', json={
            'article_ids': [first['id'], second['id']], 'decision': 'selected',
            'expected_revisions': revisions, 'expected_decision_sequences': sequences})
        assert bulk.status_code == 409
        current = {item['id']: item for item in client.get('/api/v1/articles').json()}
        assert current[first['id']]['decision_sequence'] == sequences[first['id']]
        assert current[second['id']]['decision'] == 'rejected'
        assert client.post('/api/v1/articles/decisions', json={
            'article_ids': [first['id'], second['id']], 'decision': 'selected',
            'expected_decision_sequences': {first['id']: sequences[first['id']]}}).status_code == 422
    finally:
        engine.dispose()
