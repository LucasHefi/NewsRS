from datetime import datetime, timedelta, timezone
import sqlite3
import pytest
from previous_schema import remove_music_style_schema

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import backup_bundle, live_alert_history as history
from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database


def stamp(offset=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat()


def test_classification_is_bounded_and_contains_no_track_content():
    assert history.classify_audio({'state':'ready','phase':'sending','skipped':1,'entry_id':'sensitive'}) == 'skipped'
    assert history.classify_audio({'state':'ready','phase':'waiting_invalid','skipped':1}) == 'waiting_invalid'
    assert history.classify_audio({'state':'ready','phase':[],'skipped':1}) == 'unknown'
    assert history.classify_audio({'state':'changed'}) == 'unknown'
    assert history.classify_effect({'state':'active','latency_frames':0,'clipped_samples':1}) == 'clipped'
    assert history.classify_effect({'state':'fallback','latency_frames':0,'clipped_samples':0}) == 'fallback'
    assert history.classify_effect({'state':'active','latency_frames':0,'clipped_samples':True}) == 'unknown'
    assert history.classify_effect({'state':[]}) == 'unknown'


def test_history_records_transitions_not_identifiers_and_survives_backup(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    upgrade_database(tmp_path/'newsrs.sqlite3')
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            assert history.record_observation(session, {'audio':'sending','effect':'active'}, stamp(-4))
            assert history.record_observation(session, {'audio':'waiting_invalid','effect':'clipped'}, stamp(-3))
            assert history.record_observation(session, {'audio':'waiting_invalid','effect':'clipped'}, stamp(-2))
            assert not history.record_observation(session, {'audio':'stopped','effect':'stopped'}, stamp(-20))
            assert history.record_observation(session, {'audio':'unknown','effect':'unknown'}, stamp(-1))
            assert session.execute(text('SELECT count(*) FROM live_alert_events')).scalar_one()==6
        client=TestClient(app)
        response=client.get('/api/v1/live-alert-history?limit=2')
        assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
        data=response.json()
        assert len(data['events'])==2 and data['next_before'] is not None
        assert {event['state'] for event in data['events']}=={'unknown'}
        older=client.get('/api/v1/live-alert-history',params={'limit':2,'before':data['next_before']}).json()
        assert {event['state'] for event in older['events']}=={'clipped','waiting_invalid'}
        assert 'sensitive' not in response.text
        archive=tmp_path/'history.zip'
        backup_bundle.create_backup(tmp_path,archive)
        restored=tmp_path/'restored'
        backup_bundle.restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM live_alert_events').fetchone()==(6,)
    finally: engine.dispose()


def test_previous_backup_restores_empty_new_history(tmp_path, monkeypatch):
    upgrade_database(tmp_path/'newsrs.sqlite3')
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        remove_music_style_schema(db)
        db.execute('DROP TABLE live_alert_events'); db.execute('DROP TABLE live_alert_observation')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0049_agent_scene_revisions'")
    current=backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle,'SCHEMA','0049_agent_scene_revisions')
    archive=tmp_path/'old.zip';backup_bundle.create_backup(tmp_path,archive)
    monkeypatch.setattr(backup_bundle,'SCHEMA',current)
    restored=tmp_path/'old-restored';backup_bundle.restore_backup(archive,restored)
    with sqlite3.connect(restored/'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM live_alert_events').fetchone()==(0,)
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()==(current,)


def test_existing_0049_database_upgrades_without_inventing_history(tmp_path):
    path=tmp_path/'newsrs.sqlite3'
    upgrade_database(path)
    with sqlite3.connect(path) as db:
        remove_music_style_schema(db)
        db.execute('DROP TABLE live_alert_events'); db.execute('DROP TABLE live_alert_observation')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0049_agent_scene_revisions'")
        db.execute("INSERT INTO feeds(id,title,url,enabled,created_at,updated_at) VALUES ('old-feed','Existing','https://example.org/feed',1,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')")
    upgrade_database(path)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT title FROM feeds WHERE id=?',('old-feed',)).fetchone()==('Existing',)
        assert db.execute('SELECT count(*) FROM live_alert_events').fetchone()==(0,)
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()==(backup_bundle.SCHEMA,)


def test_observer_records_manager_failure_as_unknown(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    upgrade_database(tmp_path/'newsrs.sqlite3')
    monkeypatch.setattr(history.manager,'check_live',lambda:{'state':'ready','phase':'waiting','skipped':0})
    def fail(_operation): raise OSError('sensitive test value')
    monkeypatch.setattr(history.manager,'control',fail)
    assert history.observe_once()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        assert dict(db.execute('SELECT key,state FROM live_alert_observation')) == {'audio':'waiting','effect':'unknown'}
        assert 'sensitive' not in repr(db.execute('SELECT * FROM live_alert_events').fetchall())


def test_invalid_history_prevents_backup(tmp_path):
    upgrade_database(tmp_path/'newsrs.sqlite3')
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('PRAGMA ignore_check_constraints=ON')
        db.execute('INSERT INTO live_alert_events(key,state,observed_at) VALUES (?,?,?)',
                   ('audio','not-a-state',datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')))
    archive=tmp_path/'invalid.zip'
    with pytest.raises((backup_bundle.BackupError, RuntimeError)):
        backup_bundle.create_backup(tmp_path,archive)
    assert not archive.exists()


def test_history_retention_prunes_oldest_events(tmp_path):
    upgrade_database(tmp_path/'newsrs.sqlite3')
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            old=history.timestamp(stamp(-10))
            session.execute(text('INSERT INTO live_alert_events(key,state,observed_at) VALUES (:key,:state,:stamp)'),
                            [{'key':'audio','state':'waiting','stamp':old} for _ in range(history.MAX_EVENTS+3)])
            session.commit()
            assert history.record_observation(session,{'audio':'sending','effect':'active'},stamp(-1))
            ids=session.execute(text('SELECT min(id),max(id),count(*) FROM live_alert_events')).one()
            assert ids[2]==history.MAX_EVENTS and ids[0]>1
    finally: engine.dispose()
