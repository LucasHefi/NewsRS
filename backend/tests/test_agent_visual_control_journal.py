from concurrent.futures import ThreadPoolExecutor
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_visual_control as control
from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.migrate import upgrade_database
from test_job_queue import fixture_queue
from test_visual_media import upload


def setup(tmp_path, monkeypatch):
    db, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    asset = upload(client).json()
    scene = client.post('/api/v1/visual/scenes', json={'name':'Syntetická scéna','items':[{'asset_id':asset['id']}]}).json()
    monkeypatch.setattr(control.agent_visual_bridge_status, 'context', lambda:SimpleNamespace(status='stopped',epoch='a'*32))
    return db, engine, client, scene


def proposal(scene, **changes):
    return control.Proposal.model_validate({'request_id':str(uuid4()), 'action':'start', 'epoch':'a'*32,
        'scene_id':scene['id'], 'expected_scene_revision':scene['revision'], 'allow_local_clients':True,
        'allow_current':False, **changes})


def test_review_single_dispatch_and_recovery(tmp_path, monkeypatch):
    db, engine, client, scene = setup(tmp_path, monkeypatch)
    request = proposal(scene)
    try:
        with Session(engine) as session:
            assert control.submit(request, session).status == 'pending'
            assert control.submit(request, session).status == 'pending'
        with Session(engine) as session, pytest.raises(HTTPException) as conflict:
            control.submit(request.model_copy(update={'allow_current':True}), session)
        assert conflict.value.status_code == 409
        with Session(engine) as session:
            assert control.accept(request.request_id, session).status == 'approved'
        def claim(_):
            with Session(engine) as session: return control.claim(request.request_id, session)[1]
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(claim, range(2))) == [False, True]
        with Session(engine) as session:
            result, dataset = control.take(request.request_id, session)
            assert result.status == 'executing' and len(dataset) == 64
        with Session(engine) as session:
            assert control.take(request.request_id, session)[1] is None
        with Session(engine) as session:
            assert control.finish(request.request_id, None, session).status == 'uncertain'
        with Session(engine) as session:
            assert control.claim(request.request_id, session)[0].status == 'uncertain'
        with sqlite3.connect(db) as connection:
            connection.row_factory = sqlite3.Row; control.validate_backup(connection)
            connection.execute("UPDATE agent_visual_control_requests SET dataset_tag='invalid' WHERE id=?", (request.request_id,))
            with pytest.raises(ValueError): control.validate_backup(connection)
    finally:
        client.close(); engine.dispose()


def test_policy_changes_stale_scene_and_expiry(tmp_path, monkeypatch):
    _, engine, client, scene = setup(tmp_path, monkeypatch)
    try:
        request = proposal(scene)
        with Session(engine) as session: control.submit(request, session)
        with Session(engine) as session: assert control.set_policy('start','direct',0,session)['revision'] == 1
        with Session(engine) as session: assert control.lookup(request.request_id, session).status == 'expired'
        with Session(engine) as session, pytest.raises(HTTPException): control.set_policy('start','review',0,session)
        fresh = proposal(scene)
        with Session(engine) as session: assert control.submit(fresh, session).status == 'approved'
        monkeypatch.setattr(control.agent_visual_bridge_status, 'context', lambda:SimpleNamespace(status='stopped',epoch='b'*32))
        with Session(engine) as session, pytest.raises(HTTPException): control.claim(fresh.request_id, session)
        monkeypatch.setattr(control.agent_visual_bridge_status, 'context', lambda:SimpleNamespace(status='stopped',epoch='a'*32))
        with engine.begin() as connection:
            created = time.time()-301
            connection.execute(text("UPDATE agent_visual_control_requests SET expires_at=:expires, created_at=:created WHERE id=:id"), {'created':created,'expires':created+300,'id':fresh.request_id})
        with Session(engine) as session: assert control.lookup(fresh.request_id,session).status == 'expired'
        with Session(engine) as session, pytest.raises(HTTPException): control.submit(proposal(scene, expected_scene_revision=999), session)
        with monkeypatch.context() as platform:
            platform.setattr(control.sys, 'platform', 'win32')
            with Session(engine) as session, pytest.raises(HTTPException) as unsupported: control.submit(proposal(scene), session)
            assert unsupported.value.status_code == 409
        tags = iter(('a'*64, 'b'*64))
        monkeypatch.setattr(control, '_dataset_tag', lambda:next(tags))
        with Session(engine) as session, pytest.raises(HTTPException): control.submit(proposal(scene), session)
    finally:
        client.close(); engine.dispose()


def test_backup_restore_expires_pending_and_marks_executing_uncertain(tmp_path, monkeypatch):
    db, engine, client, scene = setup(tmp_path, monkeypatch)
    first, second = proposal(scene), proposal(scene)
    try:
        with Session(engine) as session: control.submit(first, session)
        with Session(engine) as session: control.accept(first.request_id, session)
        with Session(engine) as session: assert control.claim(first.request_id, session)[1]
        with Session(engine) as session: assert control.take(first.request_id, session)[0].status == 'executing'
        with Session(engine) as session: assert control.submit(second, session).status == 'pending'
        archive = tmp_path / 'test.zip'; create_backup(tmp_path, archive)
        restored = tmp_path / 'restored'; restore_backup(archive, restored)
        with sqlite3.connect(restored / 'newsrs.sqlite3') as connection:
            results = dict(connection.execute('SELECT id,status FROM agent_visual_control_requests'))
            assert results == {first.request_id:'uncertain', second.request_id:'expired'}
        with sqlite3.connect(db) as connection:
            connection.execute("UPDATE agent_visual_control_requests SET dataset_tag='corrupt' WHERE id=?", (first.request_id,))
        with pytest.raises(BackupError): create_backup(tmp_path, tmp_path / 'invalid.zip')
    finally:
        client.close(); engine.dispose()


def test_restore_preceding_schema_creates_empty_journal(tmp_path, monkeypatch):
    db, engine, client, _ = setup(tmp_path, monkeypatch)
    client.close(); engine.dispose()
    with sqlite3.connect(db) as connection:
        connection.execute('DROP TABLE agent_obs_scene_create_requests');connection.execute('DROP TABLE agent_obs_scene_create_policy');connection.execute('DROP TABLE agent_obs_vst_dialog_policy');connection.execute('DROP TABLE agent_obs_vst_requests');connection.execute('DROP TABLE agent_obs_vst_policy');connection.execute('DROP TABLE agent_job_cancellations');connection.execute('DROP TABLE agent_prompt_creations');connection.execute('DROP TABLE agent_stream_edit_receipts');connection.execute('DROP TABLE agent_lyric_edit_receipts');connection.execute('DROP TABLE agent_scene_library_requests');connection.execute('DROP TABLE agent_scene_library_policy');connection.execute('DROP TABLE agent_library_creations');connection.execute('DROP TABLE creation_set_imports');connection.execute('DROP TABLE agent_vst3_live_check_requests');connection.execute('DROP TABLE agent_vst3_live_check_policy');connection.execute('DROP TABLE agent_vst3_snapshot_delete_requests');connection.execute('DROP TABLE agent_vst3_snapshot_delete_policy');connection.execute('DROP TABLE agent_engine_import_requests');connection.execute('DROP TABLE agent_engine_import_policy');connection.execute('DROP TABLE agent_model_partial_discard_requests');connection.execute('DROP TABLE agent_model_partial_discard_policy');connection.execute('DROP TABLE agent_manual_transfer_cancel_requests');connection.execute('DROP TABLE agent_manual_transfer_cancel_policy');connection.execute('DROP TABLE agent_provider_change_requests');connection.execute('DROP TABLE agent_provider_change_policy');connection.execute('DROP TABLE agent_session_requests');connection.execute('DROP TABLE agent_session_policy');connection.execute('DROP TABLE agent_model_removal_requests');connection.execute('DROP TABLE agent_model_removal_policy');connection.execute('DROP TABLE agent_visual_control_requests')
        connection.execute('DROP TABLE agent_visual_control_policy')
        connection.execute('ALTER TABLE local_player_report DROP COLUMN buffering');connection.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');connection.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');connection.execute('DROP TABLE IF EXISTS song_wizard_runs');connection.execute('DROP TABLE IF EXISTS local_lyric_receipts');connection.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');connection.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');connection.execute('DROP TABLE IF EXISTS agent_backup_uploads');connection.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');connection.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');connection.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');connection.execute("UPDATE alembic_version SET version_num='0091_agent_model_license'")
    archive = tmp_path / 'old.zip'
    create_backup(tmp_path, archive, source_schema='0091_agent_model_license')
    restored = tmp_path / 'restored'; restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as connection:
        assert connection.execute('SELECT version_num FROM alembic_version').fetchone() == ('0125_article_images',)
        assert connection.execute('SELECT count(*) FROM agent_visual_control_requests').fetchone() == (0,)


def test_upgrade_preceding_database_preserves_existing_content(tmp_path, monkeypatch):
    db, engine, client, scene = setup(tmp_path, monkeypatch)
    client.close(); engine.dispose()
    with sqlite3.connect(db) as connection:
        connection.execute('DROP TABLE agent_obs_scene_create_requests');connection.execute('DROP TABLE agent_obs_scene_create_policy');connection.execute('DROP TABLE agent_obs_vst_dialog_policy');connection.execute('DROP TABLE agent_obs_vst_requests');connection.execute('DROP TABLE agent_obs_vst_policy');connection.execute('DROP TABLE agent_job_cancellations');connection.execute('DROP TABLE agent_prompt_creations');connection.execute('DROP TABLE agent_stream_edit_receipts');connection.execute('DROP TABLE agent_lyric_edit_receipts');connection.execute('DROP TABLE agent_scene_library_requests');connection.execute('DROP TABLE agent_scene_library_policy');connection.execute('DROP TABLE agent_library_creations');connection.execute('DROP TABLE creation_set_imports');connection.execute('DROP TABLE agent_vst3_live_check_requests');connection.execute('DROP TABLE agent_vst3_live_check_policy');connection.execute('DROP TABLE agent_vst3_snapshot_delete_requests');connection.execute('DROP TABLE agent_vst3_snapshot_delete_policy');connection.execute('DROP TABLE agent_engine_import_requests');connection.execute('DROP TABLE agent_engine_import_policy');connection.execute('DROP TABLE agent_model_partial_discard_requests');connection.execute('DROP TABLE agent_model_partial_discard_policy');connection.execute('DROP TABLE agent_manual_transfer_cancel_requests');connection.execute('DROP TABLE agent_manual_transfer_cancel_policy');connection.execute('DROP TABLE agent_provider_change_requests');connection.execute('DROP TABLE agent_provider_change_policy');connection.execute('DROP TABLE agent_session_requests');connection.execute('DROP TABLE agent_session_policy');connection.execute('DROP TABLE agent_model_removal_requests');connection.execute('DROP TABLE agent_model_removal_policy');connection.execute('DROP TABLE agent_visual_control_requests')
        connection.execute('DROP TABLE agent_visual_control_policy')
        connection.execute('ALTER TABLE local_player_report DROP COLUMN buffering');connection.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');connection.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');connection.execute('DROP TABLE IF EXISTS song_wizard_runs');connection.execute('DROP TABLE IF EXISTS local_lyric_receipts');connection.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');connection.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');connection.execute('DROP TABLE IF EXISTS agent_backup_uploads');connection.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');connection.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');connection.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');connection.execute("UPDATE alembic_version SET version_num='0091_agent_model_license'")
    upgrade_database(db)
    with sqlite3.connect(db) as connection:
        assert connection.execute('SELECT version_num FROM alembic_version').fetchone() == ('0125_article_images',)
        assert connection.execute('SELECT id FROM visual_scenes WHERE id=?', (scene['id'],)).fetchone() == (scene['id'],)
        assert connection.execute('SELECT count(*) FROM agent_visual_control_policy').fetchone() == (0,)


def test_downgrade_refuses_to_discard_visual_policy(tmp_path, monkeypatch):
    db, engine, client, _ = setup(tmp_path, monkeypatch)
    try:
        with Session(engine) as session: control.set_policy('start', 'direct', 0, session)
        config = Config()
        config.set_main_option('script_location', str(Path(__file__).resolve().parents[1] / 'newsrs/migrations'))
        with engine.connect() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE')
            config.attributes['connection'] = connection
            with pytest.raises(RuntimeError, match='Cannot discard'):
                command.downgrade(config, '0091_agent_model_license')
            connection.rollback()
        with sqlite3.connect(db) as connection:
            assert connection.execute('SELECT version_num FROM alembic_version').fetchone() == ('0125_article_images',)
            assert connection.execute('SELECT action,mode FROM agent_visual_control_policy').fetchall() == [('start','direct')]
    finally:
        client.close(); engine.dispose()
