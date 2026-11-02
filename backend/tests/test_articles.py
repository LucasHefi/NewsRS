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
