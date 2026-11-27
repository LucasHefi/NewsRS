from previous_schema import remove_alert_history_schema

import json
from pathlib import Path
import shutil
import sqlite3
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from alembic import command
from alembic.config import Config

from newsrs import backup_bundle, vst3_api
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs import migrate
from newsrs.db import create_sqlite_engine
from newsrs.vst3_parameters import decode_parameters, encode_parameters
from test_vst3_preview import prepared


def test_parameter_serialization_is_bounded_canonical_and_finite():
    values = [{'id': 12, 'value': 0.75}, {'id': 1, 'value': 0}]
    encoded = encode_parameters(values)
    assert decode_parameters(encoded) == [{'id': 1, 'value': 0.0}, {'id': 12, 'value': 0.75}]
    for invalid in ([{'id': 1, 'value': True}], [{'id': 1, 'value': float('nan')}],
                    [{'id': -1, 'value': 0}], [{'id': 1, 'value': 2}],
                    [{'id': 1, 'value': 0}, {'id': 1, 'value': 1}], [{'id': 1, 'value': 0}] * 129):
        with pytest.raises(ValueError): encode_parameters(invalid)
    with pytest.raises(ValueError): decode_parameters('[{"value":0,"id":1}]')


def test_parameter_scan_requires_confirmation_and_matching_snapshot(prepared, monkeypatch):
    local, _, _, data, *_ = prepared
    calls = []
    monkeypatch.setattr(vst3_api, 'scan_vst3_parameters', lambda *args: calls.append(args) or [
        {'id': 42, 'title': 'Gain', 'unit': 'dB', 'steps': 0, 'flags': 1, 'default': .5, 'current': .5, 'editable': True}])
    request = {key: data[key] for key in ('host_path', 'plugin_path', 'confirmed', 'class_id', 'snapshot_signature')}
    assert local.post('/api/v1/vst3/parameters', json={**request, 'confirmed': False}).status_code == 422
    assert local.post('/api/v1/vst3/parameters', json={**request, 'snapshot_signature': 'b'*64}).status_code == 409
    assert local.post('/api/v1/vst3/parameters', json=request, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert not calls
    response = local.post('/api/v1/vst3/parameters', json=request)
    assert response.status_code == 200 and response.json()['parameters'][0]['title'] == 'Gain'
    assert response.json()['class_id'] == 'A'*32 and len(calls) == 1


def test_parameter_values_follow_preview_copy_retry_and_backup(prepared, tmp_path, monkeypatch):
    local, setup, original, data, *_ = prepared
    calls = []
    def render(source, target, **kwargs):
        calls.append(kwargs.get('parameters', [])); shutil.copyfile(source, target)
        return {'clipped_samples': 0, 'latency_samples': 0}
    monkeypatch.setattr(vst3_api, 'render_wav', render)
    values = [{'id': 42, 'value': .75}, {'id': 7, 'value': 0}]
    expected = [{'id': 7, 'value': 0.0}, {'id': 42, 'value': .75}]
    request = {**data, 'parameters': values, 'request_id': str(uuid4())}
    assert local.post('/api/v1/vst3/preview', json={**data, 'parameters': values}).status_code == 200
    result = local.post('/api/v1/vst3/render', json=request)
    assert result.status_code == 200, result.text
    copy = result.json()['artifact_id']
    assert calls == [expected, expected] and result.json()['parameters'] == expected
    assert local.post('/api/v1/vst3/render', json={**request, 'parameters': list(reversed(values))}).json()['artifact_id'] == copy
    assert local.post('/api/v1/vst3/render', json={**request, 'parameters': [{'id': 42, 'value': .5}]}).status_code == 409
    assert local.post('/api/v1/vst3/preview', json={**data, 'parameters': values + [values[0]]}).status_code == 422
    tracks = {item['id']: item for item in setup.get('/api/v1/tracks').json()}
    assert tracks[copy]['vst3_derivation']['parameters'] == expected
    archive = tmp_path / 'parameters.zip'; backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    tracks = {item['id']: item for item in TestClient(app).get('/api/v1/tracks').json()}
    assert tracks[copy]['vst3_derivation']['parameters'] == expected and tracks[copy]['vst3_derivation']['source_artifact_id'] == original


def test_recovery_preserves_parameter_provenance(prepared, monkeypatch):
    local, setup, original, data, *_ = prepared
    request = {**data, 'parameters': [{'id': 42, 'value': .75}], 'request_id': str(uuid4())}
    original_link = vst3_api.os.link
    monkeypatch.setattr(vst3_api.os, 'link', lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError('synthetic')))
    assert local.post('/api/v1/vst3/render', json=request).status_code == 409
    monkeypatch.setattr(vst3_api.os, 'link', original_link)
    recovered = local.post('/api/v1/vst3/recovery/' + request['request_id'] + '/recover', json={'confirmed': True})
    assert recovered.status_code == 200
    track = next(item for item in setup.get('/api/v1/tracks').json() if item['id'] != original)
    assert track['vst3_derivation']['parameters'] == request['parameters']


def test_old_database_and_backup_gain_empty_parameter_provenance(prepared, tmp_path, monkeypatch):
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
        db.execute('ALTER TABLE vst3_derivations DROP COLUMN parameters_json')
        db.execute('ALTER TABLE vst3_publications DROP COLUMN parameters_json')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0033_visual_text_layers'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0033_visual_text_layers')
    archive = tmp_path / 'old.zip'; backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert next(item for item in TestClient(app).get('/api/v1/tracks').json() if item['id'] == copy)['vst3_derivation']['parameters'] == []
    upgrade_database(database)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT parameters_json FROM vst3_derivations').fetchone() == ('[]',)


def test_downgrade_and_backup_do_not_discard_or_accept_invalid_provenance(prepared, tmp_path):
    local, _, _, data, *_ = prepared
    saved = local.post('/api/v1/vst3/render', json={**data, 'request_id': str(uuid4()), 'parameters': [{'id': 42, 'value': .75}]})
    assert saved.status_code == 200
    database = tmp_path / 'newsrs.sqlite3'
    engine = create_sqlite_engine(database)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    try:
        with pytest.raises(RuntimeError, match='discard VST3 parameter provenance'):
            with engine.begin() as connection:
                connection.exec_driver_sql('BEGIN IMMEDIATE')
                config.attributes['connection'] = connection
                command.downgrade(config, '0033_visual_text_layers')
    finally:
        engine.dispose()
    with sqlite3.connect(database) as db:
        assert json.loads(db.execute('SELECT parameters_json FROM vst3_derivations').fetchone()[0]) == [{'id': 42, 'value': .75}]
        db.execute("UPDATE vst3_derivations SET parameters_json='invalid'")
    with pytest.raises(backup_bundle.BackupError, match='Parametry VST3'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'invalid.zip')


def test_live_check_uses_confirmed_snapshot_and_one_silent_block(prepared, monkeypatch):
    local, _, _, data, *_ = prepared
    calls = []
    class Effect:
        latency_frames = 7
        def __init__(self, host, plugin, class_id, *, parameters):
            calls.append((class_id, parameters))
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def process(self, block):
            assert block == bytes(512 * 4)
            return block
    monkeypatch.setattr(vst3_api, 'Vst3LivePCM', Effect)
    request = {key: data[key] for key in ('host_path', 'plugin_path', 'confirmed', 'class_id', 'snapshot_signature')}
    request.update(parameters=[{'id': 42, 'value': .5}], on_failure='stop')
    assert local.post('/api/v1/vst3/live-check', json={**request, 'confirmed': False}).status_code == 422
    assert local.post('/api/v1/vst3/live-check', json={**request, 'snapshot_signature': 'b'*64}).status_code == 409
    assert local.post('/api/v1/vst3/live-check', json=request, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert not calls
    response = local.post('/api/v1/vst3/live-check', json=request)
    assert response.status_code == 200
    assert response.json() == {'checked': True, 'frames': 512, 'sample_rate': 48000, 'latency_frames': 7}
    assert calls == [(request['class_id'], [{'id': 42, 'value': .5}])]
    def fail(*args, **kwargs): raise vst3_api.Vst3Error('Testovací nekompatibilní hostitel.')
    monkeypatch.setattr(vst3_api, 'Vst3LivePCM', fail)
    assert 'nekompatibilní hostitel' in local.post('/api/v1/vst3/live-check', json=request).json()['detail']
