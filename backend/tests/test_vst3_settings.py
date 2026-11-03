from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from newsrs import backup_bundle, migrate, vst3_settings
from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database

SIGNATURE = 'a' * 64
CLASS = '0123456789ABCDEF0123456789ABCDEF'


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    return TestClient(app, client=('127.0.0.1', 1234))


def payload(**overrides):
    return {'name': 'Můj zvuk', 'snapshot_signature': SIGNATURE, 'class_id': CLASS,
            'parameters': [{'id': 42, 'value': .75}, {'id': 1, 'value': .25}], 'tail_seconds': 2, **overrides}


def listing(client, signature=SIGNATURE, cls=CLASS):
    return client.get('/api/v1/vst3/settings', params={'snapshot_signature': signature, 'class_id': cls})


def test_create_query_delete_and_conflicting_names(local):
    created = local.post('/api/v1/vst3/settings', json=payload())
    assert created.status_code == 201 and created.headers['cache-control'] == 'no-store'
    row = created.json(); assert row['name'] == 'Můj zvuk'
    assert row['parameters'] == [{'id': 1, 'value': .25}, {'id': 42, 'value': .75}]
    assert row['tail_seconds'] == 2 and row['snapshot_signature'] == SIGNATURE
    assert listing(local).json()['items'] == [row]
    assert listing(local, signature='b' * 64).json()['items'] == []
    assert listing(local, cls='F' * 32).json()['items'] == []
    assert local.post('/api/v1/vst3/settings', json=payload(name='mŮJ ZVUK')).status_code == 409
    assert local.post('/api/v1/vst3/settings', json=payload(snapshot_signature='b' * 64)).status_code == 201
    path = '/api/v1/vst3/settings/' + row['id'] + '/delete'
    assert local.post(path, json={'confirmed': False, 'snapshot_signature': SIGNATURE, 'class_id': CLASS}).status_code == 422
    assert local.post(path, json={'confirmed': True, 'snapshot_signature': 'b' * 64, 'class_id': CLASS}).status_code == 409
    assert len(listing(local).json()['items']) == 1
    removed = local.post(path, json={'confirmed': True, 'snapshot_signature': SIGNATURE, 'class_id': CLASS})
    assert removed.status_code == 200 and removed.json() == {'removed': row['id']}
    assert removed.headers['cache-control'] == 'no-store' and listing(local).json()['items'] == []
    assert len(listing(local, signature='b' * 64).json()['items']) == 1


@pytest.mark.parametrize('change', [
    {'name': '   '}, {'name': 'bad\x00name'}, {'name': 'x' * 121}, {'snapshot_signature': 'A' * 64},
    {'class_id': 'g' * 32}, {'parameters': [{'id': 1, 'value': .1}, {'id': 1, 'value': .2}]},
    {'parameters': [{'id': 1, 'value': -1}]}, {'parameters': [{'id': True, 'value': .5}]},
    {'parameters': [{'id': i, 'value': .5} for i in range(129)]}, {'tail_seconds': 11}, {'tail_seconds': True},
])
def test_invalid_settings_are_rejected_without_a_row(local, change):
    assert local.post('/api/v1/vst3/settings', json=payload(**change)).status_code == 422
    assert listing(local).json()['items'] == []


def test_requires_local_access_and_rejects_browser_origins(local):
    remote = TestClient(app, client=('192.0.2.7', 1000))
    assert remote.get('/api/v1/vst3/settings', params={'snapshot_signature': SIGNATURE, 'class_id': CLASS}).status_code == 403
    assert remote.post('/api/v1/vst3/settings', json=payload()).status_code == 403
    assert local.post('/api/v1/vst3/settings', json=payload(), headers={'Origin':'https://evil.invalid'}).status_code == 403
    assert local.post('/api/v1/vst3/settings', json=payload(), headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
    assert listing(local).json()['items'] == []


def test_concurrent_same_name_is_never_duplicated(local):
    def create(_):
        return TestClient(app, client=('127.0.0.1', 1234)).post('/api/v1/vst3/settings', json=payload()).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, range(2)))
    assert sorted(results) == [201, 409] and len(listing(local).json()['items']) == 1


def test_per_effect_limit_is_enforced_in_transaction(local, monkeypatch):
    monkeypatch.setattr(vst3_settings, 'MAX_PER_EFFECT', 1)
    assert local.post('/api/v1/vst3/settings', json=payload()).status_code == 201
    assert local.post('/api/v1/vst3/settings', json=payload(name='Další')).status_code == 409
    assert local.post('/api/v1/vst3/settings', json=payload(name='Jiný efekt', class_id='F' * 32)).status_code == 201


def test_backup_restores_saved_settings_and_rejects_corruption(local, tmp_path, monkeypatch):
    created = local.post('/api/v1/vst3/settings', json=payload()).json()
    archive = tmp_path / 'backup.zip'; backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert listing(TestClient(app, client=('127.0.0.1', 1234))).json()['items'] == [created]
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute("UPDATE vst3_parameter_settings SET parameters_json='invalid'")
    with pytest.raises(backup_bundle.BackupError, match='VST3 nastavení'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'invalid.zip')


def test_prior_schema_migrates_and_restores_with_empty_settings(local, tmp_path, monkeypatch):
    database = tmp_path / 'newsrs.sqlite3'; engine = create_sqlite_engine(database)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
            command.downgrade(config, '0035_vst3_tail')
    finally: engine.dispose()
    archive = tmp_path / 'old.zip'
    backup_bundle.create_backup(tmp_path, archive, source_schema='0035_vst3_tail')
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert listing(TestClient(app, client=('127.0.0.1', 1234))).json()['items'] == []
    upgrade_database(database)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT COUNT(*) FROM vst3_parameter_settings').fetchone() == (0,)


def test_downgrade_never_discards_saved_settings(local, tmp_path):
    assert local.post('/api/v1/vst3/settings', json=payload()).status_code == 201
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    try:
        with pytest.raises(RuntimeError, match='Cannot discard saved VST3'):
            with engine.begin() as connection:
                connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
                command.downgrade(config, '0035_vst3_tail')
    finally: engine.dispose()
    assert len(listing(local).json()['items']) == 1
