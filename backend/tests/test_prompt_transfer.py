import json
import os
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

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


def test_split_export_round_trips_large_libraries_with_history(client):
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    from newsrs.models import PromptRevision, PromptTemplate
    engine = create_sqlite_engine(Path(os.environ['NEWSRS_DATA_DIR']) / 'newsrs.sqlite3')
    with Session(engine) as session:
        for i in range(205):
            template = PromptTemplate(name=f'Český prompt {i:03}', enabled=(i % 2 == 0))
            session.add(template); session.flush()
            for sequence in range(1, 7):
                session.add(PromptRevision(template_id=template.id, sequence=sequence,
                                           instruction=f'{i}/{sequence} ' + 'ž' * 500))
        session.commit()
    assert client.get('/api/v1/prompts/export').status_code == 409
    result = client.get('/api/v1/prompts/export-parts')
    assert result.status_code == 200 and result.headers['cache-control'] == 'private, no-store'
    with ZipFile(BytesIO(result.content)) as archive:
        assert len(archive.namelist()) >= 2
        parts = [archive.read(name) for name in archive.namelist()]
    all_prompts = []
    for part in parts:
        assert len(part) <= 512 * 1024
        bundle = json.loads(part); prompts = bundle['prompts']; all_prompts.extend(prompts)
        assert len(prompts) <= 200 and sum(len(p['revisions']) for p in prompts) <= 1000
        assert client.post('/api/v1/prompts/import-preview', content=part).status_code == 200
        assert client.post('/api/v1/prompts/import', content=part).status_code == 200
    assert len(all_prompts) == 205
    assert [(p['name'], p['enabled']) for p in all_prompts] == [(f'Český prompt {i:03}', i % 2 == 0) for i in range(205)]
    assert all([entry['instruction'] for entry in p['revisions']] ==
               [f'{i}/{n} ' + 'ž' * 500 for n in range(1, 7)] for i, p in enumerate(all_prompts))
    copies = client.get('/api/v1/prompts', params={'q': 'Český prompt 204'}).json()
    assert len(copies) == 2 and {p['current']['origin'] for p in copies} == {'local', 'imported'}
    imported = next(item for item in copies if item['current']['origin'] == 'imported')
    history = client.get(f"/api/v1/prompts/{imported['id']}/revisions").json()
    assert [r['instruction'] for r in history] == [f'204/{n} ' + 'ž' * 500 for n in range(6, 0, -1)]
    engine.dispose()


def test_split_export_refuses_indivisible_history(client):
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    from newsrs.models import PromptRevision, PromptTemplate
    engine = create_sqlite_engine(Path(os.environ['NEWSRS_DATA_DIR']) / 'newsrs.sqlite3')
    with Session(engine) as session:
        template = PromptTemplate(name='Příliš mnoho verzí', enabled=True)
        session.add(template); session.flush()
        session.add_all(PromptRevision(template_id=template.id, sequence=i, instruction='Pokyn') for i in range(1, 102))
        session.commit()
    assert client.get('/api/v1/prompts/export-parts').status_code == 409
    assert len(client.get('/api/v1/prompts').json()) == 1
    engine.dispose()


def test_split_export_refuses_single_history_over_import_size(client):
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    from newsrs.models import PromptRevision, PromptTemplate
    engine = create_sqlite_engine(Path(os.environ['NEWSRS_DATA_DIR']) / 'newsrs.sqlite3')
    with Session(engine) as session:
        template = PromptTemplate(name='Velká historie', enabled=True)
        session.add(template); session.flush()
        session.add_all(PromptRevision(template_id=template.id, sequence=i, instruction='x' * 12000) for i in range(1, 46))
        session.commit()
    result = client.get('/api/v1/prompts/export-parts')
    assert result.status_code == 409 and '512 KiB' in result.json()['detail']
    assert client.get('/api/v1/prompts').json()[0]['name'] == 'Velká historie'
    engine.dispose()
