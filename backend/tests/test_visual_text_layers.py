from previous_schema import remove_alert_history_schema

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from newsrs import backup_bundle, migrate
from newsrs.db import create_sqlite_engine
from newsrs.sandbox_visual_bridge import safe_scene
from test_visual_media import visual_client


def test_text_layers_are_versioned_validated_and_restored(visual_client, tmp_path, monkeypatch):
    layer = {'content': '  Aktuální zprávy\nČesko  ', 'color': '#12abef', 'size_percent': 5, 'background': 'none'}
    response = visual_client.post('/api/v1/visual/scenes', json={'name': 'Zprávy', 'text_layers': [layer]})
    assert response.status_code == 201
    scene = response.json(); original = scene['text_layers'][0]
    assert original['content'] == 'Aktuální zprávy\nČesko' and original['color'] == '#12ABEF'
    assert (original['x_percent'], original['y_percent'], original['width_percent']) == (5, 10, 60)
    url = f"/api/v1/visual/scenes/{scene['id']}"
    for bad in ({'content': ' '}, {'content': '\0'}, {'content': 'A', 'color': '#123'},
                {'content': 'A', 'size_percent': True}, {'content': 'A', 'width_percent': 0},
                {'content': 'A', 'unexpected': 'x'}):
        assert visual_client.post('/api/v1/visual/scenes', json={'name': 'X', 'text_layers': [bad]}).status_code == 422
    assert visual_client.post('/api/v1/visual/scenes', json={'name': 'X', 'text_layers': [{'content': 'A'}] * 11}).status_code == 422
    update = visual_client.put(url, json={'name': 'Starší klient', 'expected_revision': 1})
    assert update.status_code == 200 and update.json()['text_layers'] == [original]
    assert visual_client.put(url, json={'name': 'Konflikt', 'text_layers': [], 'expected_revision': 1}).status_code == 409
    update = visual_client.put(url, json={'name': 'Bez textu', 'text_layers': [], 'expected_revision': 2})
    assert update.status_code == 200 and update.json()['text_layers'] == []
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT sequence,content FROM visual_scene_text_layers ORDER BY sequence').fetchall() == [(1, original['content']), (2, original['content'])]
        with pytest.raises(sqlite3.IntegrityError): db.execute('DELETE FROM visual_scene_text_layers')
        with pytest.raises(sqlite3.IntegrityError): db.execute("UPDATE visual_scene_text_layers SET content='změna'")
    archive = tmp_path / 'text-layers.zip'; backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert visual_client.get(url).json()['text_layers'] == []
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT sequence,content FROM visual_scene_text_layers ORDER BY sequence').fetchall() == [(1, original['content']), (2, original['content'])]


def test_previous_schema_upgrade_and_backup_keep_scene(visual_client, tmp_path, monkeypatch):
    scene = visual_client.post('/api/v1/visual/scenes', json={'name': 'Původní'}).json()
    database = tmp_path / 'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('ALTER TABLE vst3_derivations DROP COLUMN tail_seconds')
        db.execute('ALTER TABLE vst3_publications DROP COLUMN tail_seconds')
        db.execute('ALTER TABLE vst3_derivations DROP COLUMN parameters_json')
        db.execute('ALTER TABLE vst3_publications DROP COLUMN parameters_json')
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
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0032_vst3_publications'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0032_vst3_publications')
    archive = tmp_path / 'old.zip'; backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored'; backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert visual_client.get(f"/api/v1/visual/scenes/{scene['id']}").json()['text_layers'] == []
    migrate.upgrade_database(database)
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM visual_scene_text_layers').fetchone() == (0,)
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)


def test_downgrade_refuses_to_discard_text_history(visual_client, tmp_path):
    assert visual_client.post('/api/v1/visual/scenes', json={'name': 'Zprávy', 'text_layers': [{'content': 'Titulek'}]}).status_code == 201
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    try:
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            command.downgrade(config, '0033_visual_text_layers')
        with engine.begin() as connection:
            config.attributes['connection'] = connection
            with pytest.raises(RuntimeError, match='discard scene text layer history'):
                command.downgrade(config, '0032_vst3_publications')
    finally:
        engine.dispose()
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT content FROM visual_scene_text_layers').fetchone() == ('Titulek',)
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == ('0033_visual_text_layers',)


def test_bridge_filters_and_rejects_invalid_text():
    scene_id = '00000000-0000-0000-0000-000000000001'
    scene = {'id': scene_id, 'revision': 1, 'transition': 'cut', 'items': [], 'overlays': []}
    layer = {'content': '<script>text</script>', 'x_percent': 5, 'y_percent': 10, 'width_percent': 60,
             'size_percent': 4, 'opacity_percent': 100, 'color': '#FFFFFF', 'background': 'dark', 'alignment': 'left', 'secret': 'x'}
    assert safe_scene(scene, scene_id)['text_layers'] == []
    assert safe_scene({**scene, 'text_layers': [layer]}, scene_id)['text_layers'] == [{key: value for key, value in layer.items() if key != 'secret'}]
    for bad in (dict(layer, size_percent=True), dict(layer, color='#ffffff'), dict(layer, content='\0'), dict(layer, alignment='bad')):
        with pytest.raises(ValueError): safe_scene({**scene, 'text_layers': [bad]}, scene_id)
