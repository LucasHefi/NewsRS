from previous_schema import remove_feed_assignment_schema

from hashlib import sha256
import shutil
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from newsrs.article_revisions import snapshot
from newsrs.db import create_sqlite_engine
from newsrs.llm_contract import ProviderResult
from newsrs.models import Article, LyricGeneration, PluginGeneration
from newsrs.plugin_host import configured_plugin
from test_lyric_generation import setup_generation, _additional_article
from test_plugin_host import isolated_runtime

EXAMPLE = Path(__file__).resolve().parents[2] / 'examples/plugins/text-template'


def configure(tmp_path, monkeypatch):
    folder = tmp_path / 'plugin'; folder.mkdir()
    shutil.copy(EXAMPLE / 'manifest.json', folder / 'manifest.json')
    shutil.copy(EXAMPLE / 'provider.py', folder / 'provider.py')
    monkeypatch.setenv('NEWSRS_TEXT_PLUGIN_MANIFEST', str(folder / 'manifest.json'))
    return folder


def input_for(client, payload):
    info = client.get('/api/v1/lyric-generations/plugin-status').json()
    assert info['configured'] and not info['runtime_verified']
    value = {key: item for key, item in payload.items() if key != 'endpoint'}
    value.update(model='demo-template', plugin_id=info['plugin_id'], plugin_version=info['version'],
                 manifest_sha256=info['manifest_sha256'], confirm_plugin=True)
    return info, value


def test_plugin_configuration_and_permission_are_required(setup_generation, tmp_path, monkeypatch):
    client, payload, database, *_ = setup_generation
    async def forbidden(*_args, **_kwargs):
        pytest.fail('Plugin must not start during inspection or denied requests')
    monkeypatch.setattr('newsrs.plugin_host.asyncio.create_subprocess_exec', forbidden)
    monkeypatch.delenv('NEWSRS_TEXT_PLUGIN_MANIFEST', raising=False)
    assert client.get('/api/v1/lyric-generations/plugin-status').json() == {'configured': False, 'reason': 'not_configured'}
    folder = configure(tmp_path, monkeypatch)
    info, data = input_for(client, payload)
    assert info['plugin_id'] == 'newsrs-text-template'
    assert client.post('/api/v1/lyric-generations/plugin', json={**data, 'confirm_plugin': False}).status_code == 422
    assert client.post('/api/v1/lyric-generations/plugin', json={**data, 'manifest_sha256': '0' * 64}).status_code == 409
    assert client.post('/api/v1/lyric-generations/plugin', json={**data, 'plugin_version': '9.0.0'}).status_code == 409
    assert client.post('/api/v1/lyric-generations/plugin', json={**data, 'manifest_path': '/etc/passwd'}).status_code == 422
    (folder / 'provider.py').write_text('print("modified")')
    assert not client.get('/api/v1/lyric-generations/plugin-status').json()['configured']
    assert client.post('/api/v1/lyric-generations/plugin', json=data).status_code == 409
    with Session(create_sqlite_engine(database)) as session:
        assert session.scalar(select(LyricGeneration)) is None


def test_real_plugin_generation_preserves_provenance_and_backup(setup_generation, tmp_path, monkeypatch, isolated_runtime):
    from newsrs.backup_bundle import create_backup, restore_backup
    client, payload, database, article, _ = setup_generation
    folder = configure(tmp_path, monkeypatch)
    info, data = input_for(client, payload)
    response = client.post('/api/v1/lyric-generations/plugin', json=data)
    assert response.status_code == 200
    result = response.json()
    assert result['status'] == 'completed'
    lyric = client.get('/api/v1/lyrics').json()[0]
    assert lyric['origin'] == 'plugin' and lyric['current']['status'] == 'draft'
    assert lyric['current']['body'] == 'Ukázkový návrh podle titulku: Testovaci zprava'
    assert lyric['source']['article_revision_id'] == article['current_revision_id']
    origin = lyric['generation']
    assert origin['provider'] == 'plugin' and origin['plugin_id'] == info['plugin_id'] and origin['plugin_version'] == info['version']
    assert origin['plugin_manifest_sha256'] == info['manifest_sha256']
    assert origin['plugin_entrypoint_sha256'] == sha256((folder / 'provider.py').read_bytes()).hexdigest()
    from fastapi.testclient import TestClient
    from newsrs.agent_audio_api import app as agent_app
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_TOKEN', 'r' * 43)
    agent = TestClient(agent_app, base_url='http://127.0.0.1:18766', client=('127.0.0.1', 1234))
    headers = {'Authorization': 'Bearer ' + 'r' * 43}
    assert agent.get('/api/v1/lyrics', headers=headers).json()[0]['origin'] == 'plugin'
    assert agent.get(f"/api/v1/lyrics/{lyric['id']}", headers=headers).json()['generation']['plugin_manifest_sha256'] == info['manifest_sha256']
    with sqlite3.connect(database) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('UPDATE plugin_generations SET plugin_id=? WHERE generation_id=?', ('tampered', result['id']))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('DELETE FROM plugin_generations WHERE generation_id=?', (result['id'],))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('INSERT INTO plugin_generations (generation_id, plugin_id, plugin_version, manifest_sha256, entrypoint_sha256) VALUES (?, ?, ?, ?, ?)',
                       (str(uuid4()), info['plugin_id'], info['version'], info['manifest_sha256'], info['entrypoint_sha256']))
    (folder / 'provider.py').write_text('raise SystemExit(1)')
    assert client.post('/api/v1/lyric-generations/plugin', json=data).json()['id'] == result['id']
    assert client.post('/api/v1/lyric-generations/plugin', json={**data, 'request_key': str(uuid4())}).status_code == 409
    archive = tmp_path / 'plugin-backup.zip'; create_backup(tmp_path, archive)
    restored = tmp_path / 'plugin-restored'; restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    restored_lyric = client.get('/api/v1/lyrics').json()[0]
    assert restored_lyric['origin'] == 'plugin' and restored_lyric['generation'] == origin
    assert restored_lyric['current']['body'] == lyric['current']['body']


def test_plugin_draft_is_discarded_if_any_source_changes_during_execution(setup_generation, tmp_path, monkeypatch):
    client, payload, database, _, _ = setup_generation
    configure(tmp_path, monkeypatch)
    extra = _additional_article(client, monkeypatch)
    _, data = input_for(client, payload)
    data['additional_sources'] = [{'article_id': extra['id'], 'article_revision_id': extra['current_revision_id']}]
    manifest, digest, _ = configured_plugin()
    class Changing:
        async def generate(self, _request):
            engine = create_sqlite_engine(database)
            with Session(engine) as session:
                article = session.get(Article, extra['id']); article.title = 'Změněno'; snapshot(session, article); session.commit()
            engine.dispose()
            return ProviderResult('Zastaralý návrh', 'test')
    monkeypatch.setattr('newsrs.lyric_generation.configured_plugins', lambda: [(manifest, digest, Changing())])
    response = client.post('/api/v1/lyric-generations/plugin', json=data)
    assert response.json()['status'] == 'failed' and response.json()['failure_code'] == 'source_changed'
    assert client.get('/api/v1/lyrics').json() == []
    with Session(create_sqlite_engine(database)) as session:
        record = session.scalar(select(PluginGeneration))
        assert record.plugin_id == manifest.plugin_id and record.manifest_sha256 == digest


def test_backup_from_previous_schema_is_upgraded(setup_generation, tmp_path, monkeypatch):
    from newsrs import backup_bundle
    client, payload, database, *_ = setup_generation
    class FakeProvider:
        async def generate(self, request):
            return ProviderResult('Starší návrh', 'old-model')
    monkeypatch.setattr('newsrs.lyric_generation.make_provider', lambda _: FakeProvider())
    result = client.post('/api/v1/lyric-generations', json=payload).json()
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE visual_scene_overlays')
        db.execute('DROP TABLE plugin_generations')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0020_lyric_sources'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0020_lyric_sources')
    archive = tmp_path / 'old20.zip'; backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored20'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    lyric = client.get('/api/v1/lyrics').json()[0]
    assert lyric['id'] == result['document_id'] and lyric['origin'] == 'local_ai'
    assert lyric['generation']['provider'] == 'local' and lyric['generation']['plugin_id'] is None
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)
        assert db.execute('SELECT count(*) FROM plugin_generations').fetchone() == (0,)
