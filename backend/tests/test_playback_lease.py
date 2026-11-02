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
        db.execute('DROP TABLE playlist_playback_lease')
        db.execute("UPDATE alembic_version SET version_num='0016_visual_media'")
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
        db.execute('DROP TABLE playlist_playback_lease')
        db.execute("UPDATE alembic_version SET version_num='0016_visual_media'")
    upgrade_database(database)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM playlist_playback_lease').fetchone() == (0,)
        assert db.execute('SELECT id FROM visual_scenes').fetchone() == (scene['id'],)
