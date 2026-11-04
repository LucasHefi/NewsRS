"""Access journal migrations, restore and failure boundaries use disposable data."""
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest

from newsrs import backup_bundle, migrate
from newsrs.access_events import record_access_event
from newsrs.db import create_sqlite_engine
from newsrs.main import app


def _downgrade(database, revision):
    engine = create_sqlite_engine(database)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE')
            config.attributes['connection'] = connection
            command.downgrade(config, revision)
    finally:
        engine.dispose()


def test_events_survive_backup_and_refuse_data_losing_downgrade(tmp_path):
    database = tmp_path / 'newsrs.sqlite3'
    migrate.upgrade_database(database)
    ref = 'a' * 32
    assert record_access_event(database, 'login_accepted', ref)
    assert record_access_event(database, 'login_error')
    assert record_access_event(database, 'logout', ref)
    archive = tmp_path / 'backup.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(database) as db, sqlite3.connect(restored / 'newsrs.sqlite3') as restored_db:
        rows = db.execute('SELECT id,created_at,action,session_ref FROM access_events ORDER BY id').fetchall()
        assert restored_db.execute('SELECT id,created_at,action,session_ref FROM access_events ORDER BY id').fetchall() == rows
    with pytest.raises(RuntimeError, match='access history'):
        _downgrade(database, '0040_agent_playlist')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == ('0042_alert_thresholds',)
        assert db.execute('SELECT count(*) FROM access_events').fetchone() == (3,)


def test_legacy_backup_restores_empty_access_history(tmp_path):
    database = tmp_path / 'newsrs.sqlite3'
    migrate.upgrade_database(database)
    _downgrade(database, '0040_agent_playlist')
    archive = tmp_path / 'legacy.zip'
    backup_bundle.create_backup(tmp_path, archive, source_schema='0040_agent_playlist')
    restored = tmp_path / 'restored-legacy'
    backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == ('0042_alert_thresholds',)
        assert db.execute('SELECT count(*) FROM access_events').fetchone() == (0,)


def test_unsafe_or_corrupt_history_is_not_silently_exported(tmp_path):
    database = tmp_path / 'newsrs.sqlite3'
    migrate.upgrade_database(database)
    assert not record_access_event(database, 'login_accepted', 'not-an-id')
    assert not record_access_event(database, 'anything-else')
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO access_events (created_at,action,session_ref) VALUES ('not-a-date','login_rejected',NULL)")
    target = tmp_path / 'invalid.zip'
    with pytest.raises(backup_bundle.BackupError, match='Historie přístupů'):
        backup_bundle.create_backup(tmp_path, target)
    assert not target.exists()


def test_access_event_read_fails_closed_on_corrupt_data(tmp_path, monkeypatch):
    database = tmp_path / 'newsrs.sqlite3'
    migrate.upgrade_database(database)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    with sqlite3.connect(database) as db:
        db.execute("INSERT INTO access_events (created_at,action,session_ref) VALUES ('bad','login_rejected',NULL)")
    with TestClient(app) as client:
        assert client.get('/api/v1/access-events').status_code == 500


def test_concurrent_journal_writes_do_not_lose_or_duplicate_events(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    database = tmp_path / 'newsrs.sqlite3'
    migrate.upgrade_database(database)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: record_access_event(database, 'login_rejected'), range(30)))
    assert all(results)
    with sqlite3.connect(database) as db:
        rows = db.execute('SELECT id,action,session_ref FROM access_events ORDER BY id').fetchall()
    assert len(rows) == 30 and len({row[0] for row in rows}) == 30
    assert all(row[1:] == ('login_rejected', None) for row in rows)
