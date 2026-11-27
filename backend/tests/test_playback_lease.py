from previous_schema import remove_feed_assignment_schema

from concurrent.futures import ThreadPoolExecutor
import sqlite3
from types import SimpleNamespace
import zipfile

import pytest
from fastapi.testclient import TestClient

from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_visual_media import PNG
from test_job_queue import fixture_queue
from test_playlist import make_track


@pytest.fixture
def player(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    return TestClient(app)


def test_competing_players_and_expired_tokens_are_fenced(player, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr('newsrs.playback_lease.time', SimpleNamespace(time=lambda: clock[0]))
    def attempt(_): return player.post('/api/v1/playback/lease/acquire')
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(attempt, range(2)))
    assert sorted(r.status_code for r in responses) == [200, 409]
    owner = next(r for r in responses if r.status_code == 200)
    token = owner.json()['token']; assert len(token) == 43
    assert owner.headers['cache-control'] == 'no-store'
    assert player.post('/api/v1/playback/lease/heartbeat', json={'token': token}).status_code == 200
    assert player.post('/api/v1/playback/lease/release', json={'token': 'a' * 43}).json() == {'released': False}
    assert player.post('/api/v1/playback/lease/acquire').status_code == 409
    clock[0] += 21
    new_token = player.post('/api/v1/playback/lease/acquire').json()['token']
    assert new_token != token
    assert player.post('/api/v1/playback/lease/heartbeat', json={'token': token}).status_code == 409
    assert player.post('/api/v1/playback/lease/release', json={'token': token}).json() == {'released': False}
    assert player.post('/api/v1/playback/lease/acquire').status_code == 409
    assert player.post('/api/v1/playback/lease/release', json={'token': new_token}).json() == {'released': True}
    assert player.post('/api/v1/playback/lease/acquire').status_code == 200


def test_bad_origin_and_body_cannot_take_or_release_lease(player):
    assert player.post('/api/v1/playback/lease/acquire', headers={'Origin': 'https://untrusted.example'}).status_code == 403
    token = player.post('/api/v1/playback/lease/acquire').json()['token']
    assert player.post('/api/v1/playback/lease/release', json={'token': token, 'extra': True}).status_code == 422
    assert player.post('/api/v1/playback/lease/heartbeat', json={'token': 'short'}).status_code == 422
    assert player.post('/api/v1/playback/lease/acquire').status_code == 409


def test_backup_excludes_live_lease_and_restore_starts_unlocked(player, tmp_path):
    token = player.post('/api/v1/playback/lease/acquire').json()['token']
    database = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        stored = db.execute('SELECT token_hash FROM playlist_playback_lease').fetchone()[0]
        assert stored != token and len(stored) == 64
    archive = tmp_path / 'backup.zip'
    backup_bundle.create_backup(tmp_path, archive)
    with zipfile.ZipFile(archive) as source:
        dbfile = tmp_path / 'archived.sqlite3'; dbfile.write_bytes(source.read('newsrs.sqlite3'))
    with sqlite3.connect(dbfile) as db:
        assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)
    restored = tmp_path / 'restore'
    backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)
    assert player.post('/api/v1/playback/lease/heartbeat', json={'token': token}).status_code == 200


def test_restore_0016_backup_keeps_visual_media_and_adds_empty_lease(player, tmp_path, monkeypatch):
    asset = player.post('/api/v1/visual/assets', content=PNG,
                        headers={'Content-Type': 'application/octet-stream', 'X-NewsRS-Title': 'Test'}).json()
    scene = player.post('/api/v1/visual/scenes', json={'name': 'Scéna', 'items': [{'asset_id': asset['id']}]}).json()
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute('DROP TABLE visual_scene_overlays')
        db.execute('DROP TABLE plugin_generations')
        db.execute('DROP TABLE lyric_document_sources')
        db.execute('DROP TABLE lyric_generation_sources')
        db.execute('DROP TABLE playlist_playback_lease')
        db.execute('ALTER TABLE visual_scene_revisions DROP COLUMN transition')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0016_visual_media'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0016_visual_media')
    archive = tmp_path / 'legacy16.zip'; backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored16'; backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)
        assert db.execute('SELECT id FROM visual_scenes').fetchone() == (scene['id'],)
    assert (restored / 'visual-assets' / f"{asset['id']}.bin").read_bytes() == PNG


def test_normal_upgrade_from_0016_keeps_existing_scenes(player, tmp_path):
    scene = player.post('/api/v1/visual/scenes', json={'name': 'Zachovaná scéna'}).json()
    database = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE visual_scene_overlays')
        db.execute('DROP TABLE plugin_generations')
        db.execute('DROP TABLE lyric_document_sources')
        db.execute('DROP TABLE lyric_generation_sources')
        db.execute('DROP TABLE playlist_playback_lease')
        db.execute('ALTER TABLE visual_scene_revisions DROP COLUMN transition')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0016_visual_media'")
    upgrade_database(database)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)
        assert db.execute('SELECT id FROM visual_scenes').fetchone() == (scene['id'],)


def test_restore_0017_backup_adds_report_columns(player, tmp_path, monkeypatch):
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute('DROP TABLE visual_scene_overlays')
        db.execute('DROP TABLE plugin_generations')
        db.execute('DROP TABLE lyric_document_sources')
        db.execute('DROP TABLE lyric_generation_sources')
        db.execute('ALTER TABLE visual_scene_revisions DROP COLUMN transition')
        db.execute('ALTER TABLE playlist_playback_lease DROP COLUMN reported_at')
        db.execute('ALTER TABLE playlist_playback_lease DROP COLUMN reported_entry_id')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0017_playback_lease'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0017_playback_lease')
    archive = tmp_path / 'legacy17.zip'; backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored17'; backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        columns = {row[1] for row in db.execute('PRAGMA table_info(playlist_playback_lease)')}
        assert {'reported_entry_id', 'reported_at'}.issubset(columns)
        assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)


def test_current_report_is_fresh_fenced_and_respects_approval(tmp_path, monkeypatch):
    _db, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'reported')
        assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        playlist = client.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()
        entry = playlist['entries'][0]['id']
        clock = [1000.0]
        monkeypatch.setattr('newsrs.playback_lease.time', SimpleNamespace(time=lambda: clock[0]))
        token = client.post('/api/v1/playback/lease/acquire').json()['token']
        assert client.get('/api/v1/playback/lease/current').json() == {'reported': None}
        assert client.post('/api/v1/playback/lease/heartbeat', json={'token': 'b' * 43, 'entry_id': entry}).status_code == 409
        assert client.post('/api/v1/playback/lease/heartbeat', json={'token': token, 'entry_id': entry}).status_code == 200
        response = client.get('/api/v1/playback/lease/current')
        assert response.headers['cache-control'] == 'no-store'
        assert response.json()['reported'] == {'entry_id': entry, 'title': 'Píseň', 'source_title': 'Zdroj', 'reported_at': 1000.0}
        assert token not in response.text
        clock[0] += 10
        assert client.get('/api/v1/playback/lease/current').json() == {'reported': None}
        assert client.post('/api/v1/playback/lease/heartbeat', json={'token': token, 'entry_id': entry}).status_code == 200
        assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
        assert client.get('/api/v1/playback/lease/current').json() == {'reported': None}
        assert client.post('/api/v1/playback/lease/heartbeat', json={'token': token, 'entry_id': None}).status_code == 200
        assert client.post('/api/v1/playback/lease/heartbeat', json={'token': token, 'entry_id': '../../etc'}).status_code == 422
        assert client.get('/api/v1/playback/lease/current').json() == {'reported': None}
    finally:
        engine.dispose()


@pytest.mark.parametrize('change', ['decision', 'source', 'lyric', 'removed', 'missing_file'])
def test_heartbeat_rejects_revoked_playback_without_releasing_lease(tmp_path, monkeypatch, change):
    _, engine, queue, spec, client, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'revoked')
        assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        entry = client.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()['entries'][0]['id']
        token = client.post('/api/v1/playback/lease/acquire').json()['token']
        report = lambda item: client.post('/api/v1/playback/lease/heartbeat', json={'token': token, 'entry_id': item})
        assert report(entry).status_code == 200
        assert client.get('/api/v1/playback/lease/current').json()['reported']['entry_id'] == entry
        if change == 'decision':
            assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
        elif change == 'source':
            xml[0] = b'<rss><channel><item><guid>1</guid><title>Changed</title></item></channel></rss>'
            assert client.post(f'/api/v1/feeds/{feed["id"]}/refresh').status_code == 200
        elif change == 'lyric':
            lyric = client.get('/api/v1/lyrics').json()[0]
            assert client.post(f'/api/v1/lyrics/{lyric["id"]}/revisions', json={'expected_revision_id': lyric['current']['id'], 'title': 'Nový text', 'body': 'Změna'}).status_code == 200
        elif change == 'removed':
            assert client.post(f'/api/v1/playlist/entries/{entry}/remove', json={'expected_revision': 1}).status_code == 200
        else:
            (tmp_path / 'music-artifacts' / f'{track}.wav').unlink()
        assert client.get('/api/v1/playback/lease/current').json() == {'reported': None}
        rejected = report(entry)
        assert rejected.status_code == 409 and rejected.headers['x-newsrs-playback-error'] == 'not_playable'
        assert rejected.headers['cache-control'] == 'no-store' and token not in rejected.text
        assert client.post('/api/v1/playback/lease/acquire').status_code == 409
        assert report(None).status_code == 200
    finally:
        engine.dispose()
