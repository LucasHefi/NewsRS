from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from newsrs import alert_history, alerts, backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.db import create_sqlite_engine
from test_access_events import _downgrade


def sample(stamp, *, issues=(), disk='available', gpu='available'):
    return {'observed_at':stamp.isoformat(), 'issues':list(issues),
            'checks':{'disk':disk, 'feeds':'available', 'jobs':'available', 'gpu':gpu}}


def test_state_transitions_unknown_partial_stale_and_retention(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path/'newsrs.sqlite3')
    engine = create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    now = datetime.now(timezone.utc)
    try:
        with Session(engine) as db:
            assert alert_history.record_observation(db, sample(now))
            assert alert_history.record_observation(db, sample(now+timedelta(seconds=1)))
            assert alert_history.record_observation(db, sample(now+timedelta(seconds=2), issues=[{'key':'disk','severity':'critical','detail':'private-secret'}], gpu='partial'))
            assert not alert_history.record_observation(db, sample(now+timedelta(seconds=1)))
            assert alert_history.record_observation(db, sample(now+timedelta(seconds=3), issues=[{'key':'gpu_temperature','severity':'warning'}], disk='unknown', gpu='partial'))
            assert alert_history.record_observation(db, sample(now+timedelta(seconds=4)))
        client = TestClient(app)
        result = client.get('/api/v1/alert-history?limit=3')
        assert result.status_code == 200 and result.headers['cache-control'] == 'private, no-store'
        first = result.json(); assert len(first['events']) == 3 and first['next_before'] == first['events'][-1]['id']
        second = client.get('/api/v1/alert-history', params={'before':first['next_before'],'limit':30}).json()
        events = first['events'] + second['events']
        assert len(events) == 10
        assert {(e['key'],e['state'],e['coverage']) for e in events} >= {('disk','critical','available'),('disk','unknown','unknown'),('disk','normal','available'),('gpu_temperature','unknown','partial'),('gpu_temperature','warning','partial'),('gpu_temperature','normal','available')}
        assert 'private-secret' not in result.text and 'private-secret' not in str(events)
        monkeypatch.setattr(alert_history, 'MAX_EVENTS', 4)
        with Session(engine) as db:
            assert alert_history.record_observation(db, sample(now+timedelta(seconds=5), disk='unknown'))
        assert len(client.get('/api/v1/alert-history').json()['events']) == 4
        assert client.get('/api/v1/alert-history?limit=101').status_code == 422
    finally:
        engine.dispose()


def test_concurrent_observations_do_not_overwrite_newer_state(tmp_path):
    path=tmp_path/'newsrs.sqlite3'; upgrade_database(path); engine=create_sqlite_engine(path)
    now=datetime.now(timezone.utc)
    def write(value):
        with Session(engine) as session:
            return alert_history.record_observation(session, value)
    try:
        older=sample(now, issues=[{'key':'disk','severity':'critical'}])
        newer=sample(now+timedelta(seconds=1))
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(write, [older,newer]))
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT state FROM alert_observation_state WHERE key='disk'").fetchone() == ('normal',)
    finally:
        engine.dispose()


def test_clock_rollback_recovers_without_accepting_delayed_future_sample(tmp_path, monkeypatch):
    path = tmp_path/'newsrs.sqlite3'; upgrade_database(path); engine = create_sqlite_engine(path)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    original = datetime.now(timezone.utc).replace(microsecond=0)
    clock = [original]
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]
    monkeypatch.setattr(alert_history, 'datetime', Clock)
    try:
        with Session(engine) as db:
            assert alert_history.record_observation(db, sample(original, issues=[{'key':'disk','severity':'critical'}]))
            clock[0] = original - timedelta(hours=1)
            assert alert_history.record_observation(db, sample(clock[0], disk='unknown'))
            assert not alert_history.record_observation(db, sample(original + timedelta(seconds=1)))
            assert alert_history.record_observation(db, sample(clock[0] + timedelta(seconds=1), issues=[{'key':'disk','severity':'warning'}]))
        with sqlite3.connect(path) as db:
            assert db.execute("SELECT state,coverage FROM alert_observation_state WHERE key='disk'").fetchone() == ('warning', 'available')
            assert [row[0] for row in db.execute("SELECT state FROM alert_events WHERE key='disk' ORDER BY id")] == ['critical', 'unknown', 'warning']
        response = TestClient(app).get('/api/v1/alert-history')
        assert response.status_code == 200
        assert response.json()['last_observed_at'] == alert_history.timestamp((clock[0] + timedelta(seconds=1)).isoformat())
    finally:
        engine.dispose()


def test_history_backup_legacy_restore_and_corrupt_data(tmp_path):
    path=tmp_path/'newsrs.sqlite3'; upgrade_database(path); engine=create_sqlite_engine(path)
    try:
        with Session(engine) as db:
            alert_history.record_observation(db, sample(datetime.now(timezone.utc)))
        archive=tmp_path/'history.zip'; backup_bundle.create_backup(tmp_path,archive)
        restored=tmp_path/'restored'; backup_bundle.restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM alert_events').fetchone() == (4,)
        with pytest.raises(RuntimeError, match='alert history'):
            _downgrade(path, '0043_yue_duration')
        with sqlite3.connect(path) as db:
            db.execute("UPDATE alert_events SET observed_at='bad' WHERE id=1")
        with pytest.raises(backup_bundle.BackupError, match='Historie upozornění'):
            backup_bundle.create_backup(tmp_path,tmp_path/'bad.zip')
    finally:
        engine.dispose()
    legacy=tmp_path/'legacy'; legacy.mkdir(); old=legacy/'newsrs.sqlite3'
    upgrade_database(old); _downgrade(old,'0043_yue_duration')
    archive=tmp_path/'old.zip'; backup_bundle.create_backup(legacy,archive,source_schema='0043_yue_duration')
    restored=tmp_path/'restored-old'; backup_bundle.restore_backup(archive,restored)
    with sqlite3.connect(restored/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (backup_bundle.SCHEMA,)
        assert db.execute('SELECT count(*) FROM alert_events').fetchone() == (0,)


def test_monitor_runs_without_browser_and_stops_with_app(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path)); upgrade_database(tmp_path/'newsrs.sqlite3')
    monkeypatch.setattr(alerts,'disk_available',lambda:100*alerts.MIB)
    monkeypatch.setattr(alerts,'gpu_conditions',lambda *_:('unknown',None,None))
    with TestClient(app) as client:
        for _ in range(100):
            result=client.get('/api/v1/alert-history').json()
            if result['last_observed_at']: break
            time.sleep(.05)
        assert result['last_observed_at']
        assert any(event['key']=='disk' and event['state']=='critical' for event in result['events'])
        assert any(event['key']=='gpu_temperature' and event['state']=='unknown' for event in result['events'])
    import threading
    assert not any(t.name=='newsrs-alert-monitor' and t.is_alive() for t in threading.enumerate())
