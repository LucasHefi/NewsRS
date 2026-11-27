from previous_schema import remove_alert_history_schema

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import json
from pathlib import Path
import sqlite3
import zipfile

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from newsrs import backup_bundle, desktop_launcher, desktop_upgrade
from newsrs.app_lock import desktop_lock
from newsrs.main import app
from newsrs.migrate import upgrade_database
import newsrs.migrate as migrations
from test_job_queue import fixture_queue


def test_rules_persist_and_conflicts_do_not_overwrite(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    assert client.get('/api/v1/playlist/rules').json() == {'repeat': False, 'skip_invalid': False, 'auto_add_approved': False, 'revision': 0}
    updated = client.put('/api/v1/playlist/rules', json={'repeat': True, 'skip_invalid': False, 'expected_revision': 0})
    assert updated.json() == {'repeat': True, 'skip_invalid': False, 'auto_add_approved': False, 'revision': 1}
    assert updated.headers['cache-control'] == 'no-store'
    with TestClient(app) as reopened:
        assert reopened.get('/api/v1/playlist/rules').json() == updated.json()
        stale = reopened.put('/api/v1/playlist/rules', json={'repeat': False, 'skip_invalid': True, 'expected_revision': 0})
        assert stale.status_code == 409
        assert reopened.get('/api/v1/playlist/rules').json() == updated.json()
    assert client.put('/api/v1/playlist/rules', json={'repeat': 1, 'skip_invalid': False, 'expected_revision': 1}).status_code == 422
    assert client.put('/api/v1/playlist/rules', json={'repeat': True, 'skip_invalid': False, 'expected_revision': True}).status_code == 422
    assert client.put('/api/v1/playlist/rules', json={'repeat': True, 'skip_invalid': False, 'expected_revision': 1, 'other': 'x'}).status_code == 422
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)
    engine.dispose()


def test_simultaneous_rule_changes_have_one_winner(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    def change(repeat):
        return client.put('/api/v1/playlist/rules',
                          json={'repeat': repeat, 'skip_invalid': not repeat, 'expected_revision': 0}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(change, [True, False])) == [200, 409]
    assert client.get('/api/v1/playlist/rules').json()['revision'] == 1
    engine.dispose()


def test_backup_restores_saved_rules_and_old_database_upgrades(tmp_path, monkeypatch):
    database, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    saved = {'repeat': True, 'skip_invalid': True, 'expected_revision': 0}
    assert client.put('/api/v1/playlist/rules', json=saved).status_code == 200
    archive = tmp_path / 'current.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT repeat, skip_invalid, revision FROM playlist_rules').fetchall() == [(1, 1, 1)]
    engine.dispose()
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
        db.execute('DROP TABLE visual_scene_text_layers')
        db.execute('DROP TABLE vst3_publications')
        db.execute('DROP TABLE vst3_derivations')
        db.execute('ALTER TABLE playlist_events DROP COLUMN origin')
        db.execute('DROP TABLE playlist_playback_events')
        db.execute('DROP TABLE playlist_rules')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0027_feed_creations'")
    old_archive = tmp_path / 'old.zip'
    backup_bundle.create_backup(tmp_path, old_archive, source_schema='0027_feed_creations')
    old_restored = tmp_path / 'old-restored'
    backup_bundle.restore_backup(old_archive, old_restored)
    upgrade_database(database)
    for path in (database, old_restored / 'newsrs.sqlite3'):
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (backup_bundle.SCHEMA,)
            assert db.execute('SELECT count(*) FROM playlist_rules').fetchone() == (0,)


def test_backup_rejects_current_database_without_rules_table(tmp_path, monkeypatch):
    database, engine, *_ = fixture_queue(tmp_path, monkeypatch)
    engine.dispose()
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE playlist_rules')
    target = tmp_path / 'broken.zip'
    with pytest.raises(backup_bundle.BackupError):
        backup_bundle.create_backup(tmp_path, target)
    assert not target.exists()


def test_desktop_upgrade_from_0027_backs_up_before_creating_defaults(tmp_path, monkeypatch):
    database, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    engine.dispose()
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
        db.execute('DROP TABLE visual_scene_text_layers')
        db.execute('DROP TABLE vst3_publications')
        db.execute('DROP TABLE vst3_derivations')
        db.execute('ALTER TABLE playlist_events DROP COLUMN origin')
        db.execute('DROP TABLE playlist_playback_events')
        db.execute('DROP TABLE playlist_rules')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0027_feed_creations'")
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *_a, **_k: True)
    monkeypatch.setattr(desktop_upgrade, 'progress_dialog', nullcontext)
    with desktop_lock(database):
        assert desktop_launcher.prepare_database(database, allow_upgrade=True)
    archives = list((tmp_path / 'backups').glob('*.zip'))
    assert len(archives) == 1
    with zipfile.ZipFile(archives[0]) as archive:
        assert json.loads(archive.read('manifest.json'))['schema'] == '0027_feed_creations'
    assert client.get('/api/v1/playlist/rules').json() == {'repeat': False, 'skip_invalid': False, 'auto_add_approved': False, 'revision': 0}


def test_downgrade_refuses_to_discard_saved_rules(tmp_path, monkeypatch):
    database, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    assert client.put('/api/v1/playlist/rules',
                      json={'repeat': True, 'skip_invalid': False, 'expected_revision': 0}).status_code == 200
    engine.dispose()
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
        db.execute('DROP TABLE visual_scene_text_layers')
        db.execute('DROP TABLE vst3_publications')
        db.execute('DROP TABLE vst3_derivations')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0030_playlist_autofill'")
    config = Config()
    config.set_main_option('script_location', str(Path(migrations.__file__).parent / 'migrations'))
    with engine.begin() as connection:
        config.attributes['connection'] = connection
        with pytest.raises(RuntimeError, match='discard automatic playlist rule'):
            command.downgrade(config, '0027_feed_creations')
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == ('0030_playlist_autofill',)
        assert db.execute('SELECT repeat, revision FROM playlist_rules').fetchone() == (1, 1)
    engine.dispose()
