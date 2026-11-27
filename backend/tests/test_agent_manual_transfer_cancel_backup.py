import sqlite3
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from newsrs import agent_manual_transfer_cancel as journal
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from newsrs.migrate import upgrade_database
from test_agent_model_removal_context import setup


def request():return journal.Proposal(request_id=str(uuid4()),transfer_id='a'*32,operation='download',model='yue2-3b-q8_0')


def test_migrate_and_restore_previous_0095_schema(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch);local.close();agent.close();engine.dispose()
    database=tmp_path/'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0095_agent_provider_changes'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0095_agent_provider_changes')
    restored=tmp_path/'restored';restore_backup(archive,restored);upgrade_database(database)
    for target in (database,restored/'newsrs.sqlite3'):
        with sqlite3.connect(target) as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
            assert db.execute('SELECT count(*) FROM agent_manual_transfer_cancel_requests').fetchone()==(0,)


def test_restore_expires_or_marks_active_requests_uncertain_and_rejects_corruption(tmp_path,monkeypatch):
    engine,_,_,local,agent=setup(tmp_path,monkeypatch)
    try:
        pending,executing,applying=request(),request(),request()
        for item in (pending,executing,applying):
            with Session(engine) as session:journal.submit(item,session)
        for item in (executing,applying):
            with Session(engine) as session:journal.decide(item.request_id,True,session)
        with Session(engine) as session:assert journal.claim(executing.request_id,session)[1]
        with Session(engine) as session:_,nonce=journal.claim(applying.request_id,session)
        with Session(engine) as session:assert journal.take(applying.request_id,nonce,session)[1]
        archive=tmp_path/'state.zip';create_backup(tmp_path,archive)
        restored=tmp_path/'restored-state';restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert dict(db.execute('SELECT id,status FROM agent_manual_transfer_cancel_requests'))=={
                pending.request_id:'expired',executing.request_id:'uncertain',applying.request_id:'uncertain'}
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute("UPDATE agent_manual_transfer_cancel_requests SET dataset_tag='bad' WHERE id=?",(pending.request_id,))
        with pytest.raises(BackupError):create_backup(tmp_path,tmp_path/'invalid.zip')
    finally:local.close();agent.close();engine.dispose()
