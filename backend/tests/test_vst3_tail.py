from previous_schema import remove_alert_history_schema

import sqlite3
import wave
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from newsrs import backup_bundle, migrate, vst3_api
from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_vst3_preview import prepared


def _render_with_tail(source, target, **kwargs):
    tail = kwargs.get('tail_seconds', 0)
    with wave.open(str(source), 'rb') as reader:
        params = reader.getparams()
        audio = reader.readframes(reader.getnframes())
    with wave.open(str(target), 'wb') as writer:
        writer.setparams(params)
        writer.writeframes(audio + bytes(tail * 48000 * 4))
    return {'clipped_samples': 0, 'latency_samples': 0}


def test_tail_is_previewed_saved_idempotently_and_survives_backup(prepared, tmp_path, monkeypatch):
    local, setup, original, data, _, _, _ = prepared
    monkeypatch.setattr(vst3_api, 'render_wav', _render_with_tail)
    with_tail = {**data, 'tail_seconds': 1}
    preview = local.post('/api/v1/vst3/preview', json=with_tail)
    assert preview.status_code == 200 and preview.headers['x-newsrs-tail-seconds'] == '1'
    request = {**with_tail, 'request_id': str(uuid4())}
    saved = local.post('/api/v1/vst3/render', json=request)
    assert saved.status_code == 200, saved.text
    assert saved.json()['tail_seconds'] == 1
    copy = saved.json()['artifact_id']
    assert local.post('/api/v1/vst3/render', json=request).json()['artifact_id'] == copy
    assert local.post('/api/v1/vst3/render', json={**request, 'tail_seconds': 0}).status_code == 409
    track = next(item for item in setup.get('/api/v1/tracks').json() if item['id'] == copy)
    assert track['status'] == 'draft' and track['vst3_derivation']['tail_seconds'] == 1
    with wave.open(str(tmp_path / 'music-artifacts' / f'{original}.wav'), 'rb') as source, \
            wave.open(str(tmp_path / 'music-artifacts' / f'{copy}.wav'), 'rb') as output:
        assert output.getnframes() == source.getnframes() + 48000
    archive = tmp_path / 'tail-backup.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    restored_track = next(item for item in TestClient(app).get('/api/v1/tracks').json() if item['id'] == copy)
    assert restored_track['vst3_derivation']['tail_seconds'] == 1


def test_tail_provenance_is_recovered_after_interrupted_publication(prepared, monkeypatch):
    local, setup, original, data, _, _, _ = prepared
    monkeypatch.setattr(vst3_api, 'render_wav', _render_with_tail)
    original_link = vst3_api.os.link
    monkeypatch.setattr(vst3_api.os, 'link', lambda *_a, **_kw: (_ for _ in ()).throw(OSError('synthetic')))
    request = {**data, 'tail_seconds': 1, 'request_id': str(uuid4())}
    assert local.post('/api/v1/vst3/render', json=request).status_code == 409
    monkeypatch.setattr(vst3_api.os, 'link', original_link)
    assert local.get('/api/v1/vst3/render/' + request['request_id']).json()['file_state'] == 'candidate'
    recovered = local.post('/api/v1/vst3/recovery/' + request['request_id'] + '/recover', json={'confirmed': True})
    assert recovered.status_code == 200
    track = next(item for item in setup.get('/api/v1/tracks').json() if item['id'] != original)
    assert track['vst3_derivation']['tail_seconds'] == 1 and track['vst3_derivation']['recovered']


def test_recovery_refuses_pending_tail_that_disagrees_with_file_length(prepared, tmp_path, monkeypatch):
    local, _, _, data, _, _, _ = prepared
    monkeypatch.setattr(vst3_api, 'render_wav', _render_with_tail)
    original_link = vst3_api.os.link
    monkeypatch.setattr(vst3_api.os, 'link', lambda *_a, **_kw: (_ for _ in ()).throw(OSError('synthetic')))
    request = {**data, 'tail_seconds': 1, 'request_id': str(uuid4())}
    assert local.post('/api/v1/vst3/render', json=request).status_code == 409
    monkeypatch.setattr(vst3_api.os, 'link', original_link)
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute('UPDATE vst3_publications SET tail_seconds=0 WHERE request_id=?', (request['request_id'],))
    assert local.get('/api/v1/vst3/render/' + request['request_id']).json()['file_state'] == 'needs_review'
    assert local.post('/api/v1/vst3/recovery/' + request['request_id'] + '/recover', json={'confirmed': True}).status_code == 409
    with pytest.raises(backup_bundle.BackupError, match='Dozvuk|dozvuku'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'invalid-pending.zip')


@pytest.mark.parametrize('value', [-1, 11, 0.5, True, '1'])
def test_api_rejects_invalid_tail(prepared, value):
    local, _, _, data, *_ = prepared
    assert local.post('/api/v1/vst3/preview', json={**data, 'tail_seconds': value}).status_code == 422


def test_existing_database_and_backup_gain_zero_tail(prepared, tmp_path, monkeypatch):
    local, _, _, data, *_ = prepared
    copy = local.post('/api/v1/vst3/render', json={**data, 'request_id': str(uuid4())}).json()['artifact_id']
    database = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('ALTER TABLE generation_jobs DROP COLUMN prevent_early_end')
        remove_alert_history_schema(db)
        db.execute('DROP TABLE alert_thresholds')
        db.execute('DROP TABLE access_events')
        db.execute('DROP TABLE playlist_agent_events')
        db.execute('DROP TABLE article_agent_decisions')
        db.execute('DROP TABLE article_auto_selections')
        db.execute('DROP TABLE feed_selection_rules')
        db.execute('DROP TABLE vst3_parameter_settings')
        db.execute('ALTER TABLE vst3_derivations DROP COLUMN tail_seconds')
        db.execute('ALTER TABLE vst3_publications DROP COLUMN tail_seconds')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0034_vst3_parameters'")
    archive = tmp_path / 'old.zip'
    backup_bundle.create_backup(tmp_path, archive, source_schema='0034_vst3_parameters')
    restored = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    track = next(item for item in TestClient(app).get('/api/v1/tracks').json() if item['id'] == copy)
    assert track['vst3_derivation']['tail_seconds'] == 0
    upgrade_database(database)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT tail_seconds FROM vst3_derivations').fetchone() == (0,)


def test_downgrade_and_backup_reject_lost_or_inconsistent_tail(prepared, tmp_path, monkeypatch):
    local, _, _, data, *_ = prepared
    monkeypatch.setattr(vst3_api, 'render_wav', _render_with_tail)
    saved = local.post('/api/v1/vst3/render', json={**data, 'request_id': str(uuid4()), 'tail_seconds': 1})
    assert saved.status_code == 200
    database = tmp_path / 'newsrs.sqlite3'
    engine = create_sqlite_engine(database)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    try:
        with pytest.raises(RuntimeError, match='discard VST3 effect tail provenance'):
            with engine.begin() as connection:
                connection.exec_driver_sql('BEGIN IMMEDIATE')
                config.attributes['connection'] = connection
                command.downgrade(config, '0034_vst3_parameters')
    finally:
        engine.dispose()
    with sqlite3.connect(database) as db:
        db.execute('UPDATE vst3_derivations SET tail_seconds=0')
    with pytest.raises(backup_bundle.BackupError, match='Dozvuk|dozvuku'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'invalid.zip')
