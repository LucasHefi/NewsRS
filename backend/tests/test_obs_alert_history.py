from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from newsrs import obs_alert_history as monitor
from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.backup_bundle import create_backup, restore_backup


def test_opt_in_transitions_and_stale_settings(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    upgrade_database(tmp_path/'newsrs.sqlite3')
    api=TestClient(app); url='/api/v1/obs-alert-history'
    assert api.get(url).json()['state']=='disabled'
    assert api.put(url+'/settings',json={'enabled':True,'expected_revision':0}).json()['revision']==1
    assert api.put(url+'/settings',json={'enabled':False,'expected_revision':0}).status_code==409
    async def snapshot():
        return {'checked_at':datetime.now(timezone.utc).isoformat(),'active':True,'reconnecting':False}
    monkeypatch.setattr(monitor,'get_broker_snapshot',snapshot)
    observer=monitor.Observer(); assert observer.observe()
    assert api.get(url).json()['state']=='active'
    async def inactive():
        return {'checked_at':datetime.now(timezone.utc).isoformat(),'active':False,'reconnecting':False}
    monkeypatch.setattr(monitor,'get_broker_snapshot',inactive)
    assert observer.observe() and api.get(url).json()['state']=='inactive_after_active'
    assert api.put(url+'/settings',json={'enabled':False,'expected_revision':1}).json()['revision']==2
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    with Session(engine) as session:
        assert not monitor._record(session,1,'active',monitor._stamp(monitor.now()),True)
    engine.dispose()
    assert api.get(url).json()['state']=='disabled'


def test_unavailable_restoration_and_observer_restart(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    api=TestClient(app); url='/api/v1/obs-alert-history'
    assert api.put(url+'/settings',json={'enabled':True,'expected_revision':0}).status_code==200
    async def unavailable(): raise RuntimeError('private password')
    monkeypatch.setattr(monitor,'get_broker_snapshot',unavailable)
    observer=monitor.Observer();assert observer.observe()
    page=api.get(url).json();assert page['state']=='unavailable' and page['last_success_at'] is None
    assert 'private password' not in str(page)
    async def active():return {'checked_at':datetime.now(timezone.utc).isoformat(),'active':True,'reconnecting':False}
    monkeypatch.setattr(monitor,'get_broker_snapshot',active); assert observer.observe()
    assert api.get(url).json()['state']=='active'
    async def inactive():return {'checked_at':datetime.now(timezone.utc).isoformat(),'active':False,'reconnecting':False}
    monkeypatch.setattr(monitor,'get_broker_snapshot',inactive)
    assert monitor.Observer().observe() and api.get(url).json()['state']=='inactive'
    archive=tmp_path/'history.zip';create_backup(tmp_path,archive)
    restored=tmp_path/'restored';restore_backup(archive,restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    result=api.get(url).json()
    assert result['enabled'] and result['state']=='inactive' and len(result['events'])==4


def test_stale_broker_result_does_not_claim_health(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    api=TestClient(app);url='/api/v1/obs-alert-history'
    assert api.put(url+'/settings',json={'enabled':True,'expected_revision':0}).status_code==200
    async def stale():return {'checked_at':'2001-01-01T00:00:00+00:00','active':True,'reconnecting':False}
    monkeypatch.setattr(monitor,'get_broker_snapshot',stale)
    assert monitor.Observer().observe()
    result=api.get(url).json();assert result['state']=='unavailable' and result['last_success_at'] is None

def test_repeated_broker_timestamp_does_not_refresh_background_status(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));upgrade_database(tmp_path/'newsrs.sqlite3')
    clock=[datetime.now(timezone.utc).replace(microsecond=0)-timedelta(seconds=20)]
    monkeypatch.setattr(monitor,'now',lambda:clock[0])
    api=TestClient(app);url='/api/v1/obs-alert-history'
    assert api.put(url+'/settings',json={'enabled':True,'expected_revision':0}).status_code==200
    observed=[clock[0]]
    async def snapshot():return {'checked_at':observed[0].isoformat(),'active':True,'reconnecting':False}
    monkeypatch.setattr(monitor,'get_broker_snapshot',snapshot)
    observer=monitor.Observer();assert observer.observe();first=api.get(url).json();assert first['state']=='active'
    clock[0]+=timedelta(seconds=10);assert observer.observe()
    repeated=api.get(url).json();assert repeated['state']=='unavailable' and repeated['last_success_at']==first['last_success_at']
    observed[0]-=timedelta(seconds=1);clock[0]+=timedelta(seconds=1);assert observer.observe()
    observed[0]+=timedelta(seconds=1);clock[0]+=timedelta(seconds=1);assert observer.observe()
    assert api.get(url).json()['state']=='unavailable'
    observed[0]=clock[0];clock[0]+=timedelta(seconds=1);assert observer.observe()
    assert api.get(url).json()['state']=='active'
    api.close()


def test_clock_rollback_clears_future_success_and_rejects_delayed_result(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path)); upgrade_database(tmp_path/'newsrs.sqlite3')
    original = datetime.now(timezone.utc).replace(microsecond=0)
    clock = [original]
    monkeypatch.setattr(monitor, 'now', lambda: clock[0])
    api = TestClient(app); url = '/api/v1/obs-alert-history'
    assert api.put(url+'/settings', json={'enabled':True,'expected_revision':0}).status_code == 200
    async def active():
        return {'checked_at':clock[0].isoformat(), 'active':True, 'reconnecting':False}
    monkeypatch.setattr(monitor, 'get_broker_snapshot', active)
    observer = monitor.Observer(); assert observer.observe()
    assert api.get(url).json()['state'] == 'active'
    clock[0] -= timedelta(hours=1)
    async def unavailable(): raise RuntimeError('not available')
    monkeypatch.setattr(monitor, 'get_broker_snapshot', unavailable)
    assert observer.observe()
    response = api.get(url)
    assert response.status_code == 200
    assert response.json()['state'] == 'unavailable' and response.json()['last_success_at'] is None
    engine = create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            assert not monitor._record(session, 1, 'active', monitor._stamp(original + timedelta(seconds=1)), True)
    finally:
        engine.dispose()
    clock[0] += timedelta(seconds=1)
    monkeypatch.setattr(monitor, 'get_broker_snapshot', active)
    assert observer.observe()
    result = api.get(url).json()
    assert result['state'] == 'active' and result['last_success_at'] == monitor._stamp(clock[0])
