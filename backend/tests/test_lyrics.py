import sqlite3

import pytest
from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse


def test_manual_lyric_history_approval_and_source_change(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Původní zdroj", "url": "https://example.org/rss"}).json()
    xml = [b'<rss><channel><item><guid>1</guid><title>Prvni zneni</title><description>Souhrn</description></item></channel></rss>']
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml[0], None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    article = client.get("/api/v1/articles").json()[0]
    revision_id = article["current_revision_id"]
    payload = {"article_id": article["id"], "article_revision_id": revision_id, "title": "Píseň", "body": "První sloka"}
    assert client.post("/api/v1/lyrics", json=payload).status_code == 409
    assert client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"}).status_code == 200
    created = client.post("/api/v1/lyrics", json=payload)
    assert created.status_code == 201
    doc = created.json()
    assert doc["origin"] == "manual" and doc["source"]["article_revision_id"] == revision_id
    assert doc["source"]["selection_decision_id"]
    assert doc["source"]["confirmed_current"] and doc["current"]["status"] == "draft"
    path = f"/api/v1/lyrics/{doc['id']}"
    first_id = doc["current"]["id"]
    data = {"expected_revision_id": first_id, "title": "Píseň", "body": "Upravená sloka"}
    edited = client.post(f"{path}/revisions", json=data).json()
    assert edited["current"]["sequence"] == 2
    assert client.post(f"{path}/revisions", json=data).status_code == 409
    assert client.post(f"{path}/approval", json={"expected_revision_id": first_id}).status_code == 409
    approved = client.post(f"{path}/approval", json={"expected_revision_id": edited["current"]["id"]}).json()
    assert approved["current"]["status"] == "approved" and approved["current"]["sequence"] == 3
    again = client.post(f"{path}/approval", json={"expected_revision_id": approved["current"]["id"]}).json()
    assert again["current"]["id"] == approved["current"]["id"]
    edited_again = client.post(f"{path}/revisions", json={"expected_revision_id": approved["current"]["id"],
                                                         "title": "Nový název", "body": "Upravená sloka"}).json()
    assert edited_again["current"]["status"] == "draft" and edited_again["current"]["sequence"] == 4
    assert [x["status"] for x in client.get(f"{path}/revisions").json()] == ["draft", "approved", "draft", "draft"]
    assert client.patch(f"/api/v1/feeds/{feed['id']}", json={"title": "Přejmenovaný zdroj"}).status_code == 200
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Druhe zneni</title></item></channel></rss>'
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    assert client.post("/api/v1/lyrics", json=payload).status_code == 409
    stored = client.get("/api/v1/lyrics").json()[0]
    assert not stored["source"]["confirmed_current"] and stored["source"]["title"] == "Prvni zneni"
    assert stored["source"]["feed_title"] == "Původní zdroj" and stored["source"]["summary"] == "Souhrn"
    assert client.post(f"{path}/approval", json={"expected_revision_id": edited_again['current']['id']}).status_code == 409


def test_source_revision_must_belong_to_selected_article(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/rss"}).json()
    xml = b'<rss><channel><item><guid>1</guid><title>Jeden</title></item><item><guid>2</guid><title>Dva</title></item></channel></rss>'
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml, None, None, url))
    client.post(f"/api/v1/feeds/{feed['id']}/refresh")
    articles = client.get("/api/v1/articles").json()
    for article in articles:
        client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"})
    payload = {"article_id": articles[0]["id"], "article_revision_id": articles[1]["current_revision_id"],
               "title": "Název", "body": "Sloka"}
    assert client.post("/api/v1/lyrics", json=payload).status_code == 409
    assert client.get("/api/v1/lyrics").json() == []


def test_database_rejects_decision_from_another_article(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    db = tmp_path / "newsrs.sqlite3"
    upgrade_database(db)
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/rss"}).json()
    xml = b'<rss><channel><item><guid>1</guid><title>Jeden</title></item><item><guid>2</guid><title>Dva</title></item></channel></rss>'
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml, None, None, url))
    client.post(f"/api/v1/feeds/{feed['id']}/refresh")
    articles = client.get("/api/v1/articles").json()
    for article in articles:
        client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"})
    with sqlite3.connect(db) as connection:
        other_decision = connection.execute("SELECT id FROM article_decisions WHERE revision_id = ?",
                                            (articles[1]["current_revision_id"],)).fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO lyric_documents (id, article_revision_id, selection_decision_id, source_title, source_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("bad", articles[0]["current_revision_id"], other_decision, "Zdroj", "https://example.org", "2026-11-02T00:00:00Z"))
        correct_decision = connection.execute("SELECT id FROM article_decisions WHERE revision_id = ?",
                                              (articles[0]["current_revision_id"],)).fetchone()[0]
        connection.execute("INSERT INTO lyric_documents (id, article_revision_id, selection_decision_id, source_title, source_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("good", articles[0]["current_revision_id"], correct_decision, "Zdroj", "https://example.org", "2026-11-02T00:00:00Z"))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE lyric_documents SET selection_decision_id = ? WHERE id = 'good'", (other_decision,))
