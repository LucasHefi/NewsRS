from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import Article


def test_feed_configuration_persists_and_preserves_provenance(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    client = TestClient(app)
    assert client.get("/api/v1/feeds").status_code == 503
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    assert client.get("/api/v1/feeds").json() == []

    response = client.post("/api/v1/feeds", json={"title": "  Zprávy  ", "url": "https://EXAMPLE.org/rss#fragment"})
    assert response.status_code == 201
    feed = response.json()
    assert feed["title"] == "Zprávy"
    assert feed["url"] == "https://example.org/rss"
    assert feed["enabled"] is True
    assert client.get("/api/v1/feeds").json() == [feed]
    assert client.post("/api/v1/feeds", json={"title": "Stejný", "url": "https://example.org/rss"}).status_code == 409
    assert client.post("/api/v1/feeds", json={"title": "Údaje", "url": "https://name:password@example.org/rss"}).status_code == 422
    token_response = client.post("/api/v1/feeds", json={"title": "Token", "url": "https://example.org/rss?%74oken=secret"})
    assert token_response.status_code == 422
    assert "secret" not in token_response.text
    assert client.post("/api/v1/feeds", json={"title": "Lokální soubor", "url": "file:///etc/passwd"}).status_code == 422
    assert client.post("/api/v1/feeds", json={"title": "Nepovoleno", "url": "https://example.net"},
                       headers={"Origin": "https://attacker.example"}).status_code == 403
    assert client.post("/api/v1/feeds", content='{"title":"Útok","url":"https://example.net"}',
                       headers={"Content-Type": "text/plain"}).status_code == 422
    assert client.post("/api/v1/feeds", json={"title": "Nepovoleno", "url": "https://example.net"},
                       headers={"Host": "attacker.example"}).status_code == 400

    changed = client.patch(f"/api/v1/feeds/{feed['id']}", json={"url": "https://example.org/another"})
    assert changed.status_code == 200
    assert changed.json()["url"] == "https://example.org/another"
    other = client.post("/api/v1/feeds", json={"title": "Jiný", "url": "https://example.net/rss"}).json()
    assert client.patch(f"/api/v1/feeds/{other['id']}", json={"url": "https://example.org/another"}).status_code == 409
    assert client.delete(f"/api/v1/feeds/{other['id']}").status_code == 204

    updated = client.patch(f"/api/v1/feeds/{feed['id']}", json={"enabled": False},
                           headers={"Origin": "http://127.0.0.1:5173"})
    assert updated.status_code == 200
    assert updated.json()["enabled"] is False
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            session.add(Article(feed_id=feed["id"], identity_key="b" * 64, title="Existující zpráva"))
            session.commit()
    finally:
        engine.dispose()
    assert client.patch(f"/api/v1/feeds/{feed['id']}", json={"url": "https://elsewhere.example/rss"}).status_code == 409
    assert client.delete(f"/api/v1/feeds/{feed['id']}").status_code == 409
    assert len(client.get("/api/v1/feeds").json()) == 1


def test_empty_source_can_be_deleted(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org"}).json()
    assert client.delete(f"/api/v1/feeds/{feed['id']}").status_code == 204
    assert client.delete(f"/api/v1/feeds/{feed['id']}").status_code == 404
    assert client.get("/api/v1/feeds").json() == []
