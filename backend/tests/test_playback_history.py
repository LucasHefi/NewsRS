from previous_schema import remove_alert_history_schema

from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

import pytest
from newsrs import backup_bundle
from newsrs.migrate import upgrade_database
from test_job_queue import fixture_queue
from test_playlist import make_track


def setup_playlist(tmp_path, monkeypatch):
    database, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    for revision in range(2):
        artifact = make_track(tmp_path, queue, spec, f'history-{revision}')
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        result = client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': revision})
        assert result.status_code == 201
    entries = result.json()['entries']
    token = client.post('/api/v1/playback/lease/acquire').json()['token']
    return database, engine, client, entries, token


def test_history_is_idempotent_and_survives_entry_removal(tmp_path, monkeypatch):
    database, engine, client, entries, token = setup_playlist(tmp_path, monkeypatch)
    heartbeat = lambda data: client.post('/api/v1/playback/lease/heartbeat', json=data)
    first, second = str(uuid4()), str(uuid4())
    body = {'token': token, 'entry_id': entries[0]['id'], 'play_id': first}
    assert heartbeat({'token': token, 'entry_id': entries[0]['id']}).status_code == 200  # older client
    assert heartbeat(body).status_code == 200
    assert heartbeat(body).status_code == 200
    assert heartbeat({'token': token, 'entry_id': None, 'play_id': first}).status_code == 422
    assert heartbeat({'token': token, 'entry_id': entries[0]['id'], 'play_id': 'bad'}).status_code == 422
    assert heartbeat({'token': 'x' * 43, 'entry_id': entries[0]['id'], 'play_id': second}).status_code == 409
    assert heartbeat({'token': token, 'entry_id': entries[1]['id'], 'play_id': first}).status_code == 409
    assert heartbeat({'token': token, 'entry_id': None}).status_code == 200
    assert heartbeat({**body, 'play_id': second}).status_code == 200
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM playlist_playback_events').fetchone() == (2,)
    assert client.post(f"/api/v1/playlist/entries/{entries[0]['id']}/remove", json={'expected_revision': 2}).status_code == 200
    assert heartbeat({**body, 'play_id': str(uuid4())}).status_code == 409
    events = client.get('/api/v1/activity?category=playlist&limit=100')
    assert events.headers['cache-control'] == 'private, no-store'
    reported = [e for e in events.json()['events'] if e['kind'] == 'playback']
    assert len(reported) == 2 and {e['id'] for e in reported} == {first, second}
    assert all(e['action'] == 'reported' and e['title'] for e in reported)
    assert token not in events.text
    paged, cursor = [], None
    while True:
        params = {'category': 'playlist', 'limit': 1}
        if cursor:
            params['cursor'] = cursor
        page = client.get('/api/v1/activity', params=params).json()
        paged.extend(page['events'])
        cursor = page['next_cursor']
        if not cursor:
            break
    assert [e['id'] for e in paged] == [e['id'] for e in events.json()['events']]
    engine.dispose()


def test_repeated_concurrent_heartbeat_creates_one_record(tmp_path, monkeypatch):
    database, engine, client, entries, token = setup_playlist(tmp_path, monkeypatch)
    body = {'token': token, 'entry_id': entries[0]['id'], 'play_id': str(uuid4())}
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(lambda _: client.post('/api/v1/playback/lease/heartbeat', json=body).status_code, range(2))) == [200, 200]
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM playlist_playback_events').fetchone() == (1,)
    engine.dispose()


def test_history_backup_and_legacy_0028_upgrade(tmp_path, monkeypatch):
    database, engine, client, entries, token = setup_playlist(tmp_path, monkeypatch)
    identifier = str(uuid4())
    assert client.post('/api/v1/playback/lease/heartbeat', json={'token': token, 'entry_id': entries[0]['id'], 'play_id': identifier}).status_code == 200
    archive = tmp_path / 'history.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT id FROM playlist_playback_events').fetchall() == [(identifier,)]
        assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)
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
        db.execute('DROP TABLE playlist_playback_events')
        db.execute('ALTER TABLE playlist_rules DROP COLUMN auto_add_approved')
        db.execute('ALTER TABLE playlist_events DROP COLUMN origin')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0028_playlist_rules'")
    legacy = tmp_path / 'old.zip'; backup_bundle.create_backup(tmp_path, legacy, source_schema='0028_playlist_rules')
    old_restored = tmp_path / 'restored-old'; backup_bundle.restore_backup(legacy, old_restored)
    upgrade_database(database)
    for path in (database, old_restored / 'newsrs.sqlite3'):
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (backup_bundle.SCHEMA,)
            assert db.execute('SELECT count(*) FROM playlist_playback_events').fetchone() == (0,)
            assert db.execute('SELECT count(*) FROM playlist_entries').fetchone() == (2,)


def test_backup_rejects_malformed_history(tmp_path, monkeypatch):
    database, engine, client, entries, token = setup_playlist(tmp_path, monkeypatch)
    assert client.post('/api/v1/playback/lease/heartbeat', json={'token': token, 'entry_id': entries[0]['id'], 'play_id': str(uuid4())}).status_code == 200
    engine.dispose()
    with sqlite3.connect(database) as db:
        db.execute("UPDATE playlist_playback_events SET created_at='not-a-date'")
    with pytest.raises(backup_bundle.BackupError, match='Historie přehrávání'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'bad.zip')
