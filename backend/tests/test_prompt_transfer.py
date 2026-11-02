import json

import pytest
from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    return TestClient(app)


def test_prompt_export_preview_and_import_preserve_history_with_import_origin(client):
    created = client.post("/api/v1/prompts", json={"name": "Zprávy", "instruction": "První pokyn"}).json()
    path = f"/api/v1/prompts/{created['id']}"
    client.post(f"{path}/revisions", json={"expected_revision_id": created['current']['id'], "instruction": "Druhý pokyn"})
    client.patch(path, json={"enabled": False})
    export = client.get("/api/v1/prompts/export")
    assert export.status_code == 200 and "attachment" in export.headers["content-disposition"]
    bundle = export.json()
    assert bundle == {"format": "newsrs-prompts", "version": 1, "prompts": [{"name": "Zprávy", "enabled": False,
            "revisions": [{"instruction": "První pokyn"}, {"instruction": "Druhý pokyn"}]}]}
    preview = client.post("/api/v1/prompts/import-preview", content=export.content)
    assert preview.status_code == 200 and preview.json()["prompts"][0]["current_instruction"] == "Druhý pokyn"
    assert len(client.get("/api/v1/prompts").json()) == 1
    result = client.post("/api/v1/prompts/import", content=export.content)
    assert result.json() == {"added": 1, "revisions": 2}
    all_prompts = client.get("/api/v1/prompts").json()
    assert len(all_prompts) == 2
    imported = next(item for item in all_prompts if item["id"] != created["id"])
    assert imported["current"]["origin"] == "imported" and not imported["enabled"]
    versions = client.get(f"/api/v1/prompts/{imported['id']}/revisions").json()
    assert [(x["instruction"], x["origin"]) for x in versions] == [("Druhý pokyn", "imported"), ("První pokyn", "imported")]
    assert next(item for item in all_prompts if item["id"] == created["id"])["current"]["origin"] == "local"


@pytest.mark.parametrize("raw", [
    b'{"format":"newsrs-prompts","version":1,"version":1,"prompts":[]}',
    b'{"format":"newsrs-prompts","version":true,"prompts":[]}',
    b'{"format":"newsrs-prompts","version":1,"prompts":[],"extra":"x"}',
    b'{"format":"newsrs-prompts","version":1,"prompts":[{"name":"P","enabled":true,"revisions":[]}]}' ,
    b'{"format":"newsrs-prompts","version":1,"prompts":[{"name":"P","enabled":true,"revisions":[{"instruction":"\\ud800"}]}]}',
    b'not json',
])
def test_invalid_bundle_is_rejected_atomically(client, raw):
    assert client.post("/api/v1/prompts/import", content=raw).status_code == 422
    assert client.get("/api/v1/prompts").json() == []


def test_oversized_file_and_excess_revisions_are_rejected(client):
    assert client.post("/api/v1/prompts/import", content=b"x" * (512 * 1024 + 1)).status_code == 413
    prompt = {"name": "P", "enabled": True, "revisions": [{"instruction": "x"}] * 101}
    bundle = {"format": "newsrs-prompts", "version": 1, "prompts": [prompt]}
    assert client.post("/api/v1/prompts/import", content=json.dumps(bundle)).status_code == 422
    assert client.get("/api/v1/prompts").json() == []
