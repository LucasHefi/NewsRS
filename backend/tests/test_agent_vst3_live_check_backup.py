import sqlite3
from uuid import uuid4
import pytest
from sqlalchemy.orm import Session
from newsrs import agent_vst3_live_check as journal
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from newsrs.db import create_sqlite_engine
from newsrs.migrate import upgrade_database
from test_engine_install import installed_fixture
from test_agent_vst3_live_check_journal import proposal


def test_migrate_and_restore_previous_0099_schema(tmp_path,installed_fixture):
    data,_,_=installed_fixture;database=data/'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0099_vst3_snapshot_delete'")
    archive=tmp_path/'old.zip';create_backup(data,archive,source_schema='0099_vst3_snapshot_delete')
    restored=tmp_path/'restored';restore_backup(archive,restored);upgrade_database(database)
    for target in (database,restored/'newsrs.sqlite3'):
        with sqlite3.connect(target) as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
            assert db.execute('SELECT count(*) FROM agent_vst3_live_check_requests').fetchone()==(0,)


def test_restore_marks_interrupted_check_uncertain_and_rejects_corruption(tmp_path,installed_fixture):
    data,_,_=installed_fixture;engine=create_sqlite_engine(data/'newsrs.sqlite3')
    try:
        pending=proposal();active=proposal()
        for item in (pending,active):
            with Session(engine) as session:journal.submit(item,session)
        with sqlite3.connect(data/'newsrs.sqlite3') as db:db.execute("UPDATE agent_vst3_live_check_requests SET status='running',started_at=created_at WHERE id=?",(active.request_id,))
        archive=tmp_path/'state.zip';create_backup(data,archive)
        restored=tmp_path/'restored-state';restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert dict(db.execute('SELECT id,status FROM agent_vst3_live_check_requests'))=={pending.request_id:'expired',active.request_id:'uncertain'}
        with sqlite3.connect(data/'newsrs.sqlite3') as db:db.execute("UPDATE agent_vst3_live_check_requests SET dataset_tag='bad' WHERE id=?",(pending.request_id,))
        with pytest.raises(BackupError):create_backup(data,tmp_path/'invalid.zip')
    finally:engine.dispose()

def test_completed_result_survives_backup(tmp_path,installed_fixture):
    data,_,_=installed_fixture;engine=create_sqlite_engine(data/'newsrs.sqlite3');item=proposal()
    try:
        with Session(engine) as session:journal.submit(item,session)
        result=journal.Result(checked=True,frames=512,sample_rate=48000,latency_frames=9)
        with sqlite3.connect(data/'newsrs.sqlite3') as db:
            db.execute("UPDATE agent_vst3_live_check_requests SET status='completed',started_at=created_at,resolved_at=created_at,result_json=? WHERE id=?",(journal._canonical(result),item.request_id))
        archive=tmp_path/'completed.zip';create_backup(data,archive)
        restored=tmp_path/'restored-completed';restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert db.execute('SELECT status,result_json FROM agent_vst3_live_check_requests WHERE id=?',(item.request_id,)).fetchone()==('completed',journal._canonical(result))
    finally:engine.dispose()
