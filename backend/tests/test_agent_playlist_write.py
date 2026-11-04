from concurrent.futures import ThreadPoolExecutor

import pytest

from test_agent_audio_api import client, auth
from test_job_queue import fixture_queue
from test_playlist import make_track


READ = 'r' * 43
WRITE = 'w' * 43
OTHER = 'x' * 43


def test_agent_playlist_writes_are_scoped_fenced_and_limited(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', READ)
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', WRITE)
        tracks = [make_track(tmp_path, queue, spec, f'write-{i}') for i in range(3)]
        for track in tracks[:2]:
            assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        api = client(); add = '/api/v1/playlist/entries'
        data = {'artifact_id': tracks[0], 'expected_revision': 0}
        assert api.post(add, json=data).status_code == 401
        assert api.post(add, headers=auth(READ), json=data).status_code == 403
        assert api.post(add, headers=auth(OTHER), json=data).status_code == 401
        assert api.get('/api/v1/playlist', headers=auth(WRITE)).status_code == 403
        assert api.post(add, headers={**auth(WRITE), 'Origin': 'http://127.0.0.1:5173'}, json=data).status_code == 403
        assert api.post(add, headers={**auth(WRITE), 'X-Forwarded-For': '127.0.0.1'}, json=data).status_code == 403
        assert client('192.0.2.3').post(add, headers=auth(WRITE), json=data).status_code == 403
        result = api.post(add, headers=auth(WRITE), json=data)
        assert result.status_code == 200 and result.json() == {'revision': 1, 'changed': True}
        assert result.headers['cache-control'] == 'private, no-store' and WRITE not in result.text
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[1], 'expected_revision': 0}).status_code == 409
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[2], 'expected_revision': 1}).status_code == 409
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[1], 'expected_revision': 1}).json() == {'revision': 2, 'changed': True}
        entries = api.get('/api/v1/playlist', headers=auth(READ)).json()['entries']
        ids = [entry['id'] for entry in entries]
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': ids[::-1], 'expected_revision': 2}).json() == {'revision': 3, 'changed': True}
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': ids[::-1], 'expected_revision': 3}).json() == {'revision': 3, 'changed': False}
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': [ids[0], ids[0]], 'expected_revision': 3}).status_code == 409
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': ['../bad'], 'expected_revision': 3}).status_code == 422
        assert api.post(f'/api/v1/playlist/entries/{ids[0]}/remove', headers=auth(READ), json={'expected_revision': 3}).status_code == 403
        assert api.post(f'/api/v1/playlist/entries/{ids[0]}/remove', headers=auth(WRITE), json={'expected_revision': 2}).status_code == 409
        assert api.post(f'/api/v1/playlist/entries/{ids[0]}/remove', headers=auth(WRITE), json={'expected_revision': 3}).json() == {'revision': 4, 'changed': True}
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[0], 'expected_revision': True}).status_code == 422
        xml[0] = b'<rss><channel><item><guid>1</guid><title>Changed</title></item></channel></rss>'
        assert ordinary.post(f'/api/v1/feeds/{feed["id"]}/refresh').status_code == 200
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[0], 'expected_revision': 4}).status_code == 409
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', OTHER)
        assert api.post(add, headers=auth(WRITE), json={'artifact_id': tracks[0], 'expected_revision': 4}).status_code == 401
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', READ)
        assert api.get('/api/v1/playlist', headers=auth(READ)).status_code == 503
        assert api.post(add, headers=auth(READ), json=data).status_code == 503
    finally:
        engine.dispose()


def test_competing_agent_writes_cannot_overwrite_playlist(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', WRITE)
        tracks = [make_track(tmp_path, queue, spec, f'concurrent-{i}') for i in range(2)]
        for track in tracks:
            assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        api = client()
        def add(track):
            return api.post('/api/v1/playlist/entries', headers=auth(WRITE), json={'artifact_id': track, 'expected_revision': 0}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(add, tracks)) == [200, 409]
        assert len(ordinary.get('/api/v1/playlist').json()['entries']) == 1
    finally:
        engine.dispose()


def test_playlist_provenance_survives_backup_and_never_records_tokens(tmp_path, monkeypatch):
    from newsrs import backup_bundle, migrate
    from alembic import command
    from alembic.config import Config
    from pathlib import Path
    import sqlite3

    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', WRITE)
        tracks = [make_track(tmp_path, queue, spec, f'provenance-{i}') for i in range(2)]
        for track in tracks:
            assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        # A query parameter cannot forge agent provenance on the ordinary route.
        assert ordinary.post('/api/v1/playlist/entries?agent=true', json={'artifact_id': tracks[0], 'expected_revision': 0}).status_code == 201
        api = client()
        assert api.post('/api/v1/playlist/entries', headers=auth(WRITE), json={'artifact_id': tracks[1], 'expected_revision': 1}).status_code == 200
        ids = [e['id'] for e in ordinary.get('/api/v1/playlist').json()['entries']]
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': ids[::-1], 'expected_revision': 2}).status_code == 200
        assert api.put('/api/v1/playlist/order', headers=auth(WRITE), json={'entry_ids': ids[::-1], 'expected_revision': 3}).json()['changed'] is False
        assert api.post(f'/api/v1/playlist/entries/{ids[0]}/remove', headers=auth(WRITE), json={'expected_revision': 3}).status_code == 200
        page = ordinary.get('/api/v1/activity?category=playlist&limit=100')
        assert [e['action'] for e in page.json()['events']] == ['agent_removed', 'agent_reordered', 'agent_added', 'added']
        assert WRITE not in page.text
        with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM playlist_agent_events').fetchone()[0] == 3
            assert WRITE not in '\n'.join(db.iterdump())
        config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
        with pytest.raises(RuntimeError, match='Cannot discard agent playlist provenance'):
            with engine.begin() as connection:
                connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
                command.downgrade(config, '0039_vst3_chain')
        archive = tmp_path / 'agent-playlist.zip'
        backup_bundle.create_backup(tmp_path, archive)
        restored = tmp_path / 'restored-agent-playlist'
        backup_bundle.restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert ordinary.get('/api/v1/activity?category=playlist&limit=100').json() == page.json()
        with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
            event_id = db.execute('SELECT event_id FROM playlist_agent_events LIMIT 1').fetchone()[0]
            db.execute("UPDATE playlist_events SET origin='approval', action='added' WHERE id=?", (event_id,))
        with pytest.raises(backup_bundle.BackupError, match='Původ změny playlistu agenta'):
            backup_bundle.create_backup(restored, tmp_path / 'invalid-agent-playlist.zip')
    finally:
        engine.dispose()


def test_failed_provenance_write_rolls_back_playlist(tmp_path, monkeypatch):
    import sqlite3
    from sqlalchemy.exc import IntegrityError

    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN', WRITE)
        track = make_track(tmp_path, queue, spec, 'provenance-rollback')
        assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
            db.execute("CREATE TRIGGER fail_provenance BEFORE INSERT ON playlist_agent_events BEGIN SELECT RAISE(ABORT, 'test'); END")
        with pytest.raises(IntegrityError):
            client().post('/api/v1/playlist/entries', headers=auth(WRITE), json={'artifact_id': track, 'expected_revision': 0})
        playlist = ordinary.get('/api/v1/playlist').json()
        assert playlist['revision'] == 0 and playlist['entries'] == []
        with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM playlist_events').fetchone()[0] == 0
            assert db.execute('SELECT count(*) FROM playlist_agent_events').fetchone()[0] == 0
    finally:
        engine.dispose()


def test_previous_backup_restores_without_inventing_agent_provenance(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from pathlib import Path
    from newsrs import backup_bundle, migrate
    import sqlite3

    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'legacy-provenance')
        assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        assert ordinary.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).status_code == 201
        before = ordinary.get('/api/v1/activity?category=playlist').json()
        config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
            command.downgrade(config, '0039_vst3_chain')
        archive = tmp_path / 'legacy-playlist.zip'
        backup_bundle.create_backup(tmp_path, archive, source_schema='0039_vst3_chain')
        restored = tmp_path / 'restored-legacy-playlist'
        backup_bundle.restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert ordinary.get('/api/v1/activity?category=playlist').json() == before
        with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0] == backup_bundle.SCHEMA
            assert db.execute('SELECT count(*) FROM playlist_agent_events').fetchone()[0] == 0
    finally:
        engine.dispose()
