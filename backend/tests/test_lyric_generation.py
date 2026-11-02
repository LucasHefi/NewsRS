from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from threading import Thread
from uuid import uuid4
import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from newsrs.article_revisions import snapshot
from newsrs.db import create_sqlite_engine
from newsrs.llm_contract import ProviderError, ProviderFailure, ProviderResult
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import Article, LyricGeneration, utc_now
from newsrs.rss_fetch import FeedResponse


@pytest.fixture
def setup_generation(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    database = tmp_path / "newsrs.sqlite3"
    upgrade_database(database)
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zkušební zdroj", "url": "https://example.org/rss"}).json()
    xml = b'<rss><channel><item><guid>1</guid><title>Testovaci zprava</title><description>Nedostupna fakta</description></item></channel></rss>'
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml, None, None, url))
    client.post(f"/api/v1/feeds/{feed['id']}/refresh")
    article = client.get("/api/v1/articles").json()[0]
    client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"})
    prompt = client.post("/api/v1/prompts", json={"name": "Zpravodajská píseň", "instruction": "Napiš sloku."}).json()
    payload = {"request_key": str(uuid4()), "article_id": article["id"], "article_revision_id": article["current_revision_id"],
        "prompt_id": prompt["id"], "prompt_revision_id": prompt["current"]["id"], "title": "Nová píseň",
        "endpoint": "http://127.0.0.1:11434", "model": "test-model", "style": "pop", "output_limit": 100, "timeout_seconds": 10}
    return client, payload, database, article, prompt


def test_generation_saves_unapproved_lyric_with_exact_provenance_and_is_idempotent(setup_generation, monkeypatch):
    client, payload, database, _, _ = setup_generation
    calls = []
    class FakeProvider:
        async def generate(self, request):
            calls.append(request)
            assert "Testovaci zprava" not in request.input.system_instruction
            assert "Testovaci zprava" in request.input.source_message
            return ProviderResult("Vymyšlená sloka", "actual-model", 23, 7)
    monkeypatch.setattr("newsrs.lyric_generation.make_provider", lambda endpoint: FakeProvider())
    response = client.post("/api/v1/lyric-generations", json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "completed" and result["input_tokens"] == 23
    assert client.get(f"/api/v1/lyric-generations/{result['id']}").json()["document_id"] == result["document_id"]
    assert client.get(f"/api/v1/lyric-generations/by-request/{payload['request_key']}").json()["id"] == result["id"]
    lyric = client.get("/api/v1/lyrics").json()[0]
    assert lyric["origin"] == "local_ai" and lyric["current"]["status"] == "draft"
    assert lyric["current"]["body"] == "Vymyšlená sloka"
    assert lyric["source"]["article_revision_id"] == payload["article_revision_id"]
    assert lyric["generation"]["prompt_revision_id"] == payload["prompt_revision_id"]
    assert lyric["generation"]["prompt_name"] == "Zpravodajská píseň"
    assert lyric["generation"]["model_returned"] == "actual-model"
    with Session(create_sqlite_engine(database)) as session:
        row = session.get(LyricGeneration, result["id"])
        assert "Napiš sloku" in row.system_instruction and "Testovaci zprava" in row.source_message
    assert client.post("/api/v1/lyric-generations", json=payload).json()["document_id"] == result["document_id"]
    assert len(calls) == 1
    assert client.post("/api/v1/lyric-generations", json={**payload, "style": "rock"}).status_code == 409


def test_unsafe_endpoints_and_unconfirmed_source_are_rejected_without_call(setup_generation, monkeypatch):
    client, payload, _, article, _ = setup_generation
    monkeypatch.setattr("newsrs.lyric_generation.make_provider", lambda _: pytest.fail("provider was called"))
    for endpoint in ("https://api.openai.com/v1", "http://localhost:11434", "http://192.168.1.1", "http://127.0.0.1?secret=x"):
        assert client.post("/api/v1/lyric-generations", json={**payload, "endpoint": endpoint}).status_code == 422
    client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "rejected"})
    assert client.post("/api/v1/lyric-generations", json=payload).status_code == 409


def test_failure_is_safe_and_is_not_automatically_retried(setup_generation, monkeypatch):
    client, payload, *_ = setup_generation
    calls = []
    class Failing:
        async def generate(self, request):
            calls.append(1)
            raise ProviderError(ProviderFailure.NETWORK)
    monkeypatch.setattr("newsrs.lyric_generation.make_provider", lambda _: Failing())
    first = client.post("/api/v1/lyric-generations", json=payload).json()
    assert first["status"] == "failed" and first["failure_code"] == "network"
    assert client.post("/api/v1/lyric-generations", json=payload).json()["id"] == first["id"]
    assert len(calls) == 1 and client.get("/api/v1/lyrics").json() == []


def test_output_too_long_for_the_editor_is_not_saved(setup_generation, monkeypatch):
    client, payload, *_ = setup_generation
    class TooLong:
        async def generate(self, request):
            return ProviderResult("x" * 20001, "model")
    monkeypatch.setattr("newsrs.lyric_generation.make_provider", lambda _: TooLong())
    result = client.post("/api/v1/lyric-generations", json=payload).json()
    assert result["status"] == "failed" and result["failure_code"] == "invalid_output"
    assert client.get("/api/v1/lyrics").json() == []


def test_duplicate_during_running_generation_does_not_call_model_twice(setup_generation, monkeypatch):
    client, payload, *_ = setup_generation
    started, release = Event(), Event()
    calls = []
    class Waiting:
        async def generate(self, request):
            calls.append(1); started.set()
            await asyncio.to_thread(release.wait, 5)
            return ProviderResult("Sloka", "model")
    monkeypatch.setattr("newsrs.lyric_generation.make_provider", lambda _: Waiting())
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, "/api/v1/lyric-generations", json=payload)
        assert started.wait(5)
        duplicate = client.post("/api/v1/lyric-generations", json=payload)
        assert duplicate.json()["status"] == "running"
        release.set()
        assert pending.result(timeout=5).json()["status"] == "completed"
    assert len(calls) == 1 and len(client.get("/api/v1/lyrics").json()) == 1


def test_source_change_during_generation_prevents_save(setup_generation, monkeypatch):
    client, payload, database, article, _ = setup_generation
    class Changing:
        async def generate(self, request):
            engine = create_sqlite_engine(database)
            with Session(engine) as session:
                current = session.get(Article, article["id"])
                current.title = "Změněná zpráva"
                snapshot(session, current)
                session.commit()
            engine.dispose()
            return ProviderResult("Zastaralý text", "model")
    monkeypatch.setattr("newsrs.lyric_generation.make_provider", lambda _: Changing())
    result = client.post("/api/v1/lyric-generations", json=payload).json()
    assert result["status"] == "failed" and result["failure_code"] == "source_changed"
    assert client.get("/api/v1/lyrics").json() == []


def test_unknown_old_running_request_never_restarts(setup_generation, monkeypatch):
    client, payload, database, *_ = setup_generation
    started, release = Event(), Event()
    calls = []
    class Waiting:
        async def generate(self, request):
            calls.append(1); started.set()
            await asyncio.to_thread(release.wait, 5)
            return ProviderResult("Sloka", "model")
    monkeypatch.setattr("newsrs.lyric_generation.make_provider", lambda _: Waiting())
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, "/api/v1/lyric-generations", json=payload)
        assert started.wait(5)
        engine = create_sqlite_engine(database)
        with Session(engine) as session:
            from sqlalchemy import select
            record = session.scalar(select(LyricGeneration).where(LyricGeneration.request_key == payload["request_key"]))
            record.created_at = utc_now() - timedelta(seconds=30)
            session.commit()
        engine.dispose()
        assert client.get(f"/api/v1/lyric-generations/by-request/{payload['request_key']}").json()["status"] == "uncertain"
        assert client.post("/api/v1/lyric-generations", json=payload).json()["status"] == "uncertain"
        release.set()
        assert pending.result(timeout=5).json()["status"] == "completed"
    assert len(calls) == 1


def test_local_generation_over_real_loopback_to_a_test_service(setup_generation):
    client, payload, *_ = setup_generation
    received = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            received.append((self.path, self.headers.get("Authorization"),
                             json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            body = json.dumps({"model": "test-local", "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": "Text z místní testovací služby"}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 7}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    except PermissionError:
        pytest.skip("Prostředí nepovoluje místní testovací port.")
    worker = Thread(target=server.serve_forever, daemon=True); worker.start()
    try:
        result = client.post("/api/v1/lyric-generations", json={**payload, "endpoint": f"http://127.0.0.1:{server.server_port}"}).json()
    finally:
        server.shutdown(); server.server_close(); worker.join()
    assert result["status"] == "completed" and len(received) == 1
    assert received[0][0] == "/v1/chat/completions" and received[0][1] is None
    assert "Testovaci zprava" in received[0][2]["messages"][1]["content"]
    assert client.get("/api/v1/lyrics").json()[0]["current"]["body"] == "Text z místní testovací služby"
