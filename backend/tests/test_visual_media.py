from previous_schema import remove_feed_assignment_schema

import base64
import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import threading
from types import SimpleNamespace
import zipfile

import pytest
import httpx
from fastapi.testclient import TestClient

from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQaPgAAAIkAYFvkeRkAAAAAElFTkSuQmCC')


@pytest.fixture
def visual_client(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    return TestClient(app)


def upload(client, data=PNG, title='Testovaci%20obrazek'):
    return client.post('/api/v1/visual/assets', content=data, headers={'Content-Type': 'application/octet-stream', 'X-NewsRS-Title': title})


def test_scene_search_uses_current_name_and_paginates_literal_matches(visual_client):
    client = visual_client
    first = client.post('/api/v1/visual/scenes', json={'name': 'Živé zprávy 100%', 'items': []}).json()
    second = client.post('/api/v1/visual/scenes', json={'name': 'Živé zprávy večer', 'items': []}).json()
    assert len(client.get('/api/v1/visual/scenes').json()) == 2
    assert {x['id'] for x in client.get('/api/v1/visual/scenes', params={'q': 'Živé'}).json()} == {first['id'], second['id']}
    assert [x['id'] for x in client.get('/api/v1/visual/scenes', params={'q': '%'}).json()] == [first['id']]
    assert client.get('/api/v1/visual/scenes', params={'q': 'živé'}).json() == []
    assert len(client.get('/api/v1/visual/scenes', params={'q': 'Živé', 'limit': 1, 'offset': 1}).json()) == 1
    assert client.put('/api/v1/visual/scenes/' + first['id'], json={'name': 'Jiná', 'items': [], 'expected_revision': 1}).status_code == 200
    assert [x['id'] for x in client.get('/api/v1/visual/scenes', params={'q': 'Živé'}).json()] == [second['id']]
    assert client.get('/api/v1/visual/scenes', params={'q': 'x' * 201}).status_code == 422


def test_scene_client_identifier_allows_precise_reconciliation_without_overwrite(visual_client):
    scene_id = '68ad66c1-7f6b-4a86-b208-8bc065a914ae'
    url = '/api/v1/visual/scenes'
    created = visual_client.post(url, params={'scene_id': scene_id}, json={'name': 'Nová scéna'})
    assert created.status_code == 201 and created.json()['id'] == scene_id
    assert visual_client.get(f'{url}/{scene_id}').json()['name'] == 'Nová scéna'
    assert visual_client.post(url, params={'scene_id': scene_id}, json={'name': 'Jiná'}).status_code == 409
    assert visual_client.get(f'{url}/{scene_id}').json()['name'] == 'Nová scéna'
    assert visual_client.post(url, params={'scene_id': 'neplatné'}, json={'name': 'Jiná'}).status_code == 422


def test_historical_scene_can_be_read_and_saved_as_new_revision(visual_client):
    client = visual_client
    asset = upload(client).json()
    scene = client.post('/api/v1/visual/scenes', json={'name': 'Původní', 'items': [{'asset_id': asset['id'], 'caption': 'Starší'}],
        'overlays': [{'asset_id': asset['id']}], 'text_layers': [{'content': 'Původní text'}]}).json()
    url = '/api/v1/visual/scenes/' + scene['id']
    changed = client.put(url, json={'name': 'Novější', 'items': [], 'overlays': [], 'text_layers': [], 'transition': 'fade', 'expected_revision': 1})
    assert changed.status_code == 200 and changed.json()['revision'] == 2
    old = client.get(url + '/revisions/1')
    assert old.status_code == 200 and old.headers['cache-control'] == 'private, no-store'
    assert old.json()['items'][0]['caption'] == 'Starší' and old.json()['text_layers'][0]['content'] == 'Původní text'
    assert client.get(url + '/revisions/3').status_code == 404
    assert client.get(url + '/revisions/0').status_code == 422
    payload = {'name': 'Původní', 'items': [{'asset_id': asset['id'], 'caption': 'Starší'}],
               'overlays': [{'asset_id': asset['id']}], 'text_layers': [{'content': 'Původní text'}], 'transition': 'cut', 'expected_revision': 2}
    restored = client.put(url, json=payload)
    assert restored.status_code == 200 and restored.json()['revision'] == 3
    assert client.get(url + '/revisions/2').json()['name'] == 'Novější'
    assert client.put(url, json=payload).status_code == 409


def test_scene_history_pages_reach_versions_older_than_200(visual_client, tmp_path):
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'První'}).json()
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.executemany('INSERT INTO visual_scene_revisions(scene_id,sequence,name,created_at,transition) VALUES (?,?,?,?,?)',
                       [(scene['id'], number, f'Verze {number}', scene['created_at'], 'cut') for number in range(2, 206)])
        db.execute('UPDATE visual_scenes SET current_revision=205 WHERE id=?', (scene['id'],))
    url = '/api/v1/visual/scenes/' + scene['id'] + '/history'
    assert len(visual_client.get(url).json()) == 200
    assert [row['sequence'] for row in visual_client.get(url, params={'limit': 25, 'offset': 200}).json()] == [5, 4, 3, 2, 1]
    assert visual_client.get(url, params={'limit': 201}).status_code == 422
    assert visual_client.get(url, params={'offset': -1}).status_code == 422


def test_windows_disk_worker_waits_for_active_write_after_repeated_cancellation():
    from newsrs.visual_media import _disk_work_wait
    started, release = threading.Event(), threading.Event()
    def write(_fd):
        started.set()
        if not release.wait(5): raise RuntimeError('Test worker timed out')
    async def exercise():
        task = asyncio.create_task(_disk_work_wait(0, write))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0.01)
            assert not task.done()
            release.set()
            with pytest.raises(asyncio.CancelledError): await task
        finally:
            release.set()
    asyncio.run(exercise())


def test_windows_media_files_can_be_disabled_without_changing_data(visual_client, tmp_path, monkeypatch):
    from newsrs import visual_media
    client = visual_client
    asset = upload(client).json()
    path = tmp_path / 'visual-assets' / (asset['id'] + '.bin')
    monkeypatch.setattr(visual_media, 'sys', SimpleNamespace(platform='win32'))
    app.dependency_overrides[visual_media._windows_media_enabled] = lambda: False
    try:
        assert client.get('/api/v1/visual/capabilities').json() == {'media_files_available': False}
        assert upload(client).status_code == 501
        assert client.get(f"/api/v1/visual/assets/{asset['id']}/content").status_code == 501
        assert client.delete(f"/api/v1/visual/assets/{asset['id']}").status_code == 501
        assert path.read_bytes() == PNG
        assert client.get('/api/v1/visual/assets').json()[0]['id'] == asset['id']
    finally:
        app.dependency_overrides.pop(visual_media._windows_media_enabled, None)


def test_upload_private_asset_detected_without_trusting_filename_and_supports_range(visual_client, tmp_path):
    response = upload(visual_client)
    assert visual_client.get('/api/v1/visual/capabilities').json() == {'media_files_available': True}
    assert response.status_code == 201
    asset = response.json(); assert asset['media_type'] == 'image/png' and asset['title'] == 'Testovaci obrazek'
    stored = tmp_path / 'visual-assets' / (asset['id'] + '.bin')
    assert stored.read_bytes() == PNG and stored.stat().st_mode & 0o077 == 0
    result = visual_client.get(f"/api/v1/visual/assets/{asset['id']}/content", headers={'Range': 'bytes=2-7'})
    assert result.status_code == 206 and result.content == PNG[2:8]
    assert result.headers['content-type'] == 'image/png' and result.headers['x-content-type-options'] == 'nosniff'
    assert result.headers['content-range'] == f'bytes 2-7/{len(PNG)}'
    assert visual_client.get(f"/api/v1/visual/assets/{asset['id']}/content", headers={'Range': 'bytes=999-'}).status_code == 416
    assert visual_client.get('/api/v1/visual/assets/../../etc/passwd/content').status_code == 404
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT sha256 FROM visual_assets WHERE id=?', (asset['id'],)).fetchone()[0] == sha256(PNG).hexdigest()
    assert visual_client.get('/api/v1/visual/assets').json()[0]['id'] == asset['id']


def test_invalid_imports_are_rejected_and_temporary_files_removed(visual_client, tmp_path, monkeypatch):
    assert upload(visual_client, b'<svg onload="evil()"/>').status_code == 415
    assert upload(visual_client, b'').status_code in (413, 422)
    assert upload(visual_client, PNG, title='%00').status_code == 422
    assert visual_client.post('/api/v1/visual/assets', content=PNG, headers={'Origin': 'https://untrusted.example', 'X-NewsRS-Title': 'x'}).status_code == 403
    monkeypatch.setattr('newsrs.visual_media.MAX_FILE', 16)
    assert upload(visual_client, PNG).status_code == 413
    folder = tmp_path / 'visual-assets'
    assert not folder.exists() or list(folder.iterdir()) == []


def test_slow_import_times_out_and_releases_temporary_file(visual_client, tmp_path, monkeypatch):
    monkeypatch.setattr('newsrs.visual_media.UPLOAD_TIMEOUT_SECONDS', 0.05)
    async def execute():
        async def chunks():
            yield PNG[:8]
            await asyncio.sleep(0.2)
            yield PNG[8:]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client:
            return await client.post('/api/v1/visual/assets', content=chunks(), headers={'X-NewsRS-Title': 'slow'})
    assert asyncio.run(execute()).status_code == 408
    assert list((tmp_path / 'visual-assets').iterdir()) == []
    assert upload(visual_client).status_code == 201


def test_import_limit_is_explicit_and_releases_capacity(visual_client):
    from newsrs.visual_media import _upload_slots
    assert _upload_slots.acquire(blocking=False) and _upload_slots.acquire(blocking=False)
    try:
        assert upload(visual_client).status_code == 429
    finally:
        _upload_slots.release(); _upload_slots.release()
    assert upload(visual_client).status_code == 201


def test_import_detects_insufficient_disk_space_before_writing(visual_client, tmp_path, monkeypatch):
    monkeypatch.setattr('newsrs.visual_media.os.fstatvfs', lambda _: SimpleNamespace(f_bavail=1, f_frsize=4096))
    assert upload(visual_client).status_code == 507
    assert list((tmp_path / 'visual-assets').iterdir()) == []


def test_only_known_signatures_are_accepted_and_video_header_is_not_claimed_valid():
    from newsrs.visual_media import _media_type
    assert _media_type(b'\x00\x00\x00\x18ftypisom') == 'video/mp4'
    assert _media_type(b'\x1a\x45\xdf\xa3xxxx') == 'video/webm'
    assert _media_type(b'RIFFxxxxWEBP') == 'image/webp'
    assert _media_type(b'\xff\xd8\xffxxxx') == 'image/jpeg'
    assert _media_type(b'<svg>') is None


def test_missing_tampered_and_symlinked_assets_are_not_served(visual_client, tmp_path):
    client = visual_client; asset = upload(client).json(); path = tmp_path / 'visual-assets' / (asset['id'] + '.bin')
    url = f"/api/v1/visual/assets/{asset['id']}/content"
    assert client.get(url).content == PNG
    path.write_bytes(PNG[:-1] + bytes([PNG[-1] ^ 1]))
    assert client.get(url).status_code == 409
    path.unlink(); outside = tmp_path / 'outside'; outside.write_bytes(PNG); path.symlink_to(outside)
    assert client.get(url).status_code == 409
    path.unlink(); assert client.get(url).status_code == 404


def test_symlinked_library_folder_rejected(visual_client, tmp_path):
    outside = tmp_path / 'outside'; outside.mkdir()
    (tmp_path / 'visual-assets').symlink_to(outside, target_is_directory=True)
    assert upload(visual_client).status_code == 409
    assert list(outside.iterdir()) == []


def test_scenes_are_versioned_concurrent_safe_and_reference_assets(visual_client, tmp_path):
    client = visual_client
    first = upload(client).json()
    second = upload(client, PNG, 'Druhy').json()
    payload = {'name': 'Zpravodajská scéna', 'items': [
        {'asset_id': first['id'], 'duration_seconds': 8, 'fit': 'cover', 'caption': 'Titulek'},
        {'asset_id': second['id'], 'duration_seconds': 12, 'fit': 'contain', 'caption': ''}]}
    scene = client.post('/api/v1/visual/scenes', json=payload).json()
    assert scene['revision'] == 1 and [item['title'] for item in scene['items']] == ['Testovaci obrazek', 'Druhy']
    edited = {'name': 'Upravená scéna', 'items': list(reversed(payload['items'])), 'expected_revision': 1}
    assert client.put(f"/api/v1/visual/scenes/{scene['id']}", json=edited).json()['revision'] == 2
    current = client.get(f"/api/v1/visual/scenes/{scene['id']}")
    assert current.status_code == 200 and current.headers['cache-control'] == 'no-store'
    assert current.json()['revision'] == 2 and current.json()['items'][0]['asset_id'] == second['id']
    assert client.get('/api/v1/visual/scenes/not-a-scene').status_code == 404
    assert client.put(f"/api/v1/visual/scenes/{scene['id']}", json=edited).status_code == 409
    assert [row['sequence'] for row in client.get(f"/api/v1/visual/scenes/{scene['id']}/history").json()] == [2, 1]
    assert client.post('/api/v1/visual/scenes', json={'name': 'X', 'items': [{'asset_id': '00000000-0000-0000-0000-000000000000'}]}).status_code == 409
    assert client.post('/api/v1/visual/scenes', json={'name': 'X', 'items': [{'asset_id': first['id'], 'duration_seconds': 1}]}).status_code == 422
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        with pytest.raises(sqlite3.IntegrityError): db.execute('UPDATE visual_scene_items SET caption=?', ('changed',))
    assert client.get('/api/v1/visual/scenes').json()[0]['items'][0]['asset_id'] == second['id']


def test_concurrent_scene_updates_preserve_winner(visual_client):
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'Scene'}).json()
    def change(name):
        return visual_client.put(f"/api/v1/visual/scenes/{scene['id']}", json={'name': name, 'items': [], 'expected_revision': 1}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(change, ['První', 'Druhá'])) == [200, 409]


def test_unused_asset_deletion_removes_file_and_respects_origin(visual_client, tmp_path):
    asset = upload(visual_client).json(); url = f"/api/v1/visual/assets/{asset['id']}"
    path = tmp_path / 'visual-assets' / (asset['id'] + '.bin')
    assert visual_client.delete(url, headers={'Origin': 'https://untrusted.example'}).status_code == 403
    assert path.exists()
    result = visual_client.delete(url)
    assert result.status_code == 200 and result.json() == {'id': asset['id'], 'file_removed': True, 'directory_synced': True}
    assert not path.exists() and visual_client.get('/api/v1/visual/assets').json() == []
    assert visual_client.get(url + '/content').status_code == 404
    assert visual_client.delete(url).status_code == 404
    assert backup_bundle.create_backup(tmp_path, tmp_path / 'after-delete.zip')['visual_assets'] == 0


@pytest.mark.parametrize('field', ['items', 'overlays'])
def test_deletion_refuses_asset_in_any_scene_revision(visual_client, tmp_path, field):
    asset = upload(visual_client).json(); url = f"/api/v1/visual/assets/{asset['id']}"
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'Scéna', field: [{'asset_id': asset['id']}]}).json()
    assert visual_client.delete(url).status_code == 409
    update = visual_client.put(f"/api/v1/visual/scenes/{scene['id']}", json={'name': 'Scéna', 'items': [], 'overlays': [], 'expected_revision': 1})
    assert update.status_code == 200
    result = visual_client.delete(url)
    assert result.status_code == 409 and 'historii' in result.json()['detail']
    assert visual_client.get(url + '/content').content == PNG
    assert backup_bundle.create_backup(tmp_path, tmp_path / 'history.zip')['visual_assets'] == 1


def test_deletion_and_new_scene_cannot_leave_missing_reference(visual_client, tmp_path):
    asset = upload(visual_client).json(); url = f"/api/v1/visual/assets/{asset['id']}"
    def delete(): return visual_client.delete(url).status_code
    def save(): return visual_client.post('/api/v1/visual/scenes', json={'name': 'Souběh', 'items': [{'asset_id': asset['id']}]}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(delete); b = pool.submit(save); statuses = (a.result(), b.result())
    assert statuses in ((200, 409), (409, 201))
    path = tmp_path / 'visual-assets' / (asset['id'] + '.bin')
    assert path.exists() == (statuses == (409, 201))


def test_deletion_preserves_record_when_file_is_missing_or_unsafe(visual_client, tmp_path):
    asset = upload(visual_client).json(); url = f"/api/v1/visual/assets/{asset['id']}"
    path = tmp_path / 'visual-assets' / (asset['id'] + '.bin')
    path.unlink()
    assert visual_client.delete(url).status_code == 409
    outside = tmp_path / 'outside'; outside.write_bytes(PNG); path.symlink_to(outside)
    assert visual_client.delete(url).status_code == 409
    assert outside.read_bytes() == PNG and visual_client.get('/api/v1/visual/assets').json()[0]['id'] == asset['id']


def test_deletion_reports_failure_to_remove_file_after_commit(visual_client, tmp_path, monkeypatch):
    asset = upload(visual_client).json(); path = tmp_path / 'visual-assets' / (asset['id'] + '.bin')
    original = os.unlink
    def fail_asset(name, *args, **kwargs):
        if name == asset['id'] + '.bin': raise OSError('test')
        return original(name, *args, **kwargs)
    monkeypatch.setattr('newsrs.visual_media.os.unlink', fail_asset)
    response = visual_client.delete(f"/api/v1/visual/assets/{asset['id']}")
    assert response.status_code == 200 and response.json()['file_removed'] is False
    assert path.exists() and visual_client.get('/api/v1/visual/assets').json() == []


def test_backup_and_restore_include_visual_files_and_scene(visual_client, tmp_path, monkeypatch):
    client = visual_client; asset = upload(client).json()
    scene = client.post('/api/v1/visual/scenes', json={'name': 'Záloha scény', 'transition': 'fade', 'items': [{'asset_id': asset['id']}]}).json()
    archive = tmp_path / 'visual.zip'; summary = backup_bundle.create_backup(tmp_path, archive)
    assert summary['visual_assets'] == 1
    with zipfile.ZipFile(archive) as zip_file:
        assert zip_file.read(f"visual-assets/{asset['id']}.bin") == PNG
    restored = tmp_path / 'restored-visual'; outcome = backup_bundle.restore_backup(archive, restored)
    assert outcome['visual_assets'] == 1
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    restored_scene = client.get('/api/v1/visual/scenes').json()[0]
    assert restored_scene['id'] == scene['id'] and restored_scene['transition'] == 'fade'
    assert client.get(f"/api/v1/visual/assets/{asset['id']}/content").content == PNG


def test_missing_visual_fails_backup_and_corrupted_archive_fails_restore(visual_client, tmp_path):
    asset = upload(visual_client).json(); filename = f"visual-assets/{asset['id']}.bin"
    archive = tmp_path / 'good.zip'; backup_bundle.create_backup(tmp_path, archive)
    broken = tmp_path / 'bad.zip'
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(broken, 'w', compression=zipfile.ZIP_STORED) as target:
        for name in source.namelist():
            content = source.read(name)
            target.writestr(name, content[:-1] + bytes([content[-1] ^ 1]) if name == filename else content)
    with pytest.raises(backup_bundle.BackupError): backup_bundle.restore_backup(broken, tmp_path / 'not-restored')
    assert not (tmp_path / 'not-restored').exists()
    (tmp_path / filename).unlink()
    with pytest.raises(backup_bundle.BackupError): backup_bundle.create_backup(tmp_path, tmp_path / 'not-created.zip')
    assert not (tmp_path / 'not-created.zip').exists()


def test_backup_rejects_scene_referencing_missing_current_revision(visual_client, tmp_path):
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'Scene'}).json()
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute('UPDATE visual_scenes SET current_revision=2 WHERE id=?', (scene['id'],))
    archive = tmp_path / 'invalid-scene.zip'
    with pytest.raises(backup_bundle.BackupError, match='chybějící verzi'):
        backup_bundle.create_backup(tmp_path, archive)
    assert not archive.exists()


def test_0015_backup_is_upgraded_without_visual_files(visual_client, tmp_path, monkeypatch):
    database = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE visual_scene_overlays')
        db.execute('DROP TABLE plugin_generations')
        db.execute('DROP TABLE lyric_document_sources')
        db.execute('DROP TABLE lyric_generation_sources')
        for table in ('playlist_playback_lease', 'visual_scene_items', 'visual_scene_revisions', 'visual_scenes', 'visual_assets'):
            db.execute(f'DROP TABLE {table}')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0015_stream_profiles'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0015_stream_profiles')
    archive = tmp_path / 'old15.zip'; backup_bundle.create_backup(tmp_path, archive)
    legacy = tmp_path / 'old15-original-manifest.zip'
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(legacy, 'w', compression=zipfile.ZIP_STORED) as target:
        for name in source.namelist():
            content = source.read(name)
            if name == 'manifest.json':
                manifest = json.loads(content)
                del manifest['visual_assets']
                content = json.dumps(manifest).encode('utf-8')
            target.writestr(name, content)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    destination = tmp_path / 'restored15'; backup_bundle.restore_backup(legacy, destination)
    with sqlite3.connect(destination / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)
        assert db.execute('SELECT COUNT(*) FROM visual_assets').fetchone() == (0,)


def test_transitions_are_versioned_and_validated(visual_client, tmp_path):
    asset = upload(visual_client).json()
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'Scéna', 'items': [{'asset_id': asset['id']}]}).json()
    assert scene['transition'] == 'cut'
    body = {'name': 'Scéna', 'items': [{'asset_id': asset['id']}], 'transition': 'fade', 'expected_revision': 1}
    updated = visual_client.put(f"/api/v1/visual/scenes/{scene['id']}", json=body)
    assert updated.status_code == 200 and updated.json()['transition'] == 'fade'
    assert visual_client.put(f"/api/v1/visual/scenes/{scene['id']}", json=body).status_code == 409
    assert visual_client.post('/api/v1/visual/scenes', json={'name': 'X', 'transition': 'invalid'}).status_code == 422
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT transition FROM visual_scene_revisions WHERE scene_id=? ORDER BY sequence', (scene['id'],)).fetchall() == [('cut',), ('fade',)]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE visual_scene_revisions SET transition='fade' WHERE scene_id=? AND sequence=1", (scene['id'],))


def test_previous_scene_database_and_backup_upgrade_to_cut(visual_client, tmp_path, monkeypatch):
    asset = upload(visual_client).json()
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'Stará scéna', 'items': [{'asset_id': asset['id']}]}).json()
    database = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE visual_scene_overlays')
        db.execute('DROP TABLE plugin_generations')
        db.execute('DROP TABLE lyric_document_sources')
        db.execute('DROP TABLE lyric_generation_sources')
        db.execute('ALTER TABLE visual_scene_revisions DROP COLUMN transition')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0018_playback_report'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0018_playback_report')
    archive = tmp_path / 'old18.zip'
    backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    upgrade_database(database)
    assert visual_client.get(f"/api/v1/visual/scenes/{scene['id']}").json()['transition'] == 'cut'
    restored = tmp_path / 'old18-restored'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    result = visual_client.get(f"/api/v1/visual/scenes/{scene['id']}")
    assert result.status_code == 200 and result.json()['transition'] == 'cut'
    assert result.json()['items'][0]['asset_id'] == asset['id']
