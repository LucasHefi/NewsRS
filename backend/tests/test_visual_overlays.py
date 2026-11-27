from previous_schema import remove_feed_assignment_schema

import sqlite3

import pytest

from newsrs import backup_bundle
from newsrs.migrate import upgrade_database
from test_visual_media import upload, visual_client


def test_layers_are_versioned_checked_and_preserved_in_backup(visual_client, tmp_path, monkeypatch):
    image = upload(visual_client, title='Logo').json()
    video = upload(visual_client, b'\x00\x00\x00\x0cftypisom', 'Video').json()
    layer = {'asset_id': image['id'], 'x_percent': 70, 'y_percent': 6, 'width_percent': 24, 'opacity_percent': 80}
    response = visual_client.post('/api/v1/visual/scenes', json={'name': 'Scéna', 'items': [{'asset_id': video['id']}], 'overlays': [layer]})
    assert response.status_code == 201
    scene = response.json(); assert scene['overlays'][0] == {**layer, 'title': 'Logo', 'media_type': 'image/png'}
    url = f"/api/v1/visual/scenes/{scene['id']}"
    assert visual_client.post('/api/v1/visual/scenes', json={'name': 'X', 'overlays': [{'asset_id': '00000000-0000-0000-0000-000000000000'}]}).status_code == 409
    assert visual_client.post('/api/v1/visual/scenes', json={'name': 'X', 'overlays': [dict(layer, width_percent=0)]}).status_code == 422
    assert visual_client.post('/api/v1/visual/scenes', json={'name': 'X', 'overlays': [layer] * 11}).status_code == 422
    edited = visual_client.put(url, json={'name': 'Nová scéna', 'items': [], 'overlays': [dict(layer, x_percent=10)], 'expected_revision': 1})
    assert edited.status_code == 200 and edited.json()['overlays'][0]['x_percent'] == 10
    assert visual_client.put(url, json={'name': 'Stará', 'expected_revision': 1}).status_code == 409
    older_client = visual_client.put(url, json={'name': 'Starší klient', 'items': [], 'expected_revision': 2})
    assert older_client.status_code == 200 and older_client.json()['overlays'] == edited.json()['overlays']
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT sequence,x_percent FROM visual_scene_overlays ORDER BY sequence').fetchall() == [(1, 70), (2, 10), (3, 10)]
        with pytest.raises(sqlite3.IntegrityError): db.execute('DELETE FROM visual_scene_overlays')
    archive = tmp_path / 'overlays.zip'; backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert visual_client.get(url).json()['overlays'] == edited.json()['overlays']
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT sequence,x_percent FROM visual_scene_overlays ORDER BY sequence').fetchall() == [(1, 70), (2, 10), (3, 10)]


def test_previous_schema_upgrade_and_backup_restore_keep_scene(visual_client, tmp_path, monkeypatch):
    image = upload(visual_client).json()
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'Původní', 'items': [{'asset_id': image['id']}]}).json()
    database = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE visual_scene_overlays')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0021_plugin_generation'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0021_plugin_generation')
    archive = tmp_path / 'old21.zip'; backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert visual_client.get(f"/api/v1/visual/scenes/{scene['id']}").json()['overlays'] == []
    upgrade_database(database)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM visual_scene_overlays').fetchone() == (0,)
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)


def test_overlay_order_and_explicit_removal(visual_client):
    first = upload(visual_client, title='Prvn%C3%AD').json()
    second = upload(visual_client, title='Druh%C3%A1').json()
    layers = [{'asset_id': first['id']}, {'asset_id': second['id'], 'opacity_percent': 50}]
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'Vrstvy', 'overlays': layers}).json()
    assert [item['asset_id'] for item in scene['overlays']] == [first['id'], second['id']]
    url = f"/api/v1/visual/scenes/{scene['id']}"
    response = visual_client.put(url, json={'name': 'Vrstvy', 'overlays': list(reversed(layers)), 'expected_revision': 1})
    assert [item['asset_id'] for item in response.json()['overlays']] == [second['id'], first['id']]
    response = visual_client.put(url, json={'name': 'Bez vrstev', 'overlays': [], 'expected_revision': 2})
    assert response.status_code == 200 and response.json()['overlays'] == []


def test_video_overlay_is_versioned_and_restored(visual_client, tmp_path, monkeypatch):
    video = upload(visual_client, b'\x00\x00\x00\x0cftypisom', 'Video').json()
    layer = {'asset_id': video['id'], 'width_percent': 40, 'opacity_percent': 75}
    response = visual_client.post('/api/v1/visual/scenes', json={'name': 'S videem', 'overlays': [layer]})
    assert response.status_code == 201
    scene = response.json()
    assert scene['overlays'][0]['media_type'] == 'video/mp4'
    url = f"/api/v1/visual/scenes/{scene['id']}"
    edited = visual_client.put(url, json={'name': 'Změna', 'overlays': [layer], 'expected_revision': 1})
    assert edited.status_code == 200
    archive = tmp_path / 'video-layer.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-video'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert visual_client.get(url).json()['overlays'] == edited.json()['overlays']
    assert visual_client.get(f"/api/v1/visual/assets/{video['id']}/content").content == b'\x00\x00\x00\x0cftypisom'
