from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace

from test_job_queue import fixture_queue

from newsrs import alerts
from newsrs.job_queue import JobQueue
from newsrs.models import utc_now


def test_alert_snapshot_deduplicates_categories_and_recovers_without_exposing_secrets(tmp_path, monkeypatch):
    database, engine, queue, spec, client, feed, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setattr(alerts, 'disk_available', lambda: 5 * alerts.GIB)
    monkeypatch.setattr(alerts, 'gpu_conditions', lambda *_: ('unknown', None, None))
    second = client.post('/api/v1/feeds', json={'title': 'Další', 'url': 'https://example.org/second'}).json()
    disabled = client.post('/api/v1/feeds', json={'title': 'Vypnutý', 'url': 'https://example.org/disabled'}).json()
    with sqlite3.connect(database) as db:
        db.execute("UPDATE feeds SET last_refresh_error='private-token-here' WHERE id IN (?, ?, ?)", (feed['id'], second['id'], disabled['id']))
        db.execute('UPDATE feeds SET enabled=0 WHERE id=?', (disabled['id'],))
    job, _ = queue.enqueue('alert-test', spec)
    lease = queue.claim()
    queue.fail(job.id, lease.token, 'worker_error')
    interrupted, _ = queue.enqueue('interrupted-test', spec)
    queue.claim(lease_seconds=5)
    recovery = JobQueue(engine, clock=lambda: utc_now() + timedelta(seconds=6))
    assert recovery.recover_expired() == 1
    cancelled, _ = queue.enqueue('cancelled-test', spec)
    queue.cancel(cancelled.id)
    with sqlite3.connect(database) as db:
        actual = datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
        db.execute('UPDATE generation_jobs SET updated_at=? WHERE id=?', (actual, interrupted.id))
    response = client.get('/api/v1/alerts')
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    assert 'private-token-here' not in response.text and 'example.org' not in response.text
    by_key = {item['key']: item for item in response.json()['issues']}
    assert by_key['feeds']['count'] == 2 and by_key['jobs']['count'] == 2 and len(by_key) == 2
    assert response.json()['checks']['gpu'] == 'unknown' and response.json()['checks']['obs'] == 'not_monitored'
    with sqlite3.connect(database) as db:
        db.execute('UPDATE feeds SET last_refresh_error=NULL WHERE id IN (?, ?)', (feed['id'], second['id']))
        old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(timespec='microseconds').replace('+00:00', 'Z')
        db.execute('UPDATE generation_jobs SET updated_at=? WHERE id IN (?, ?)', (old, job.id, interrupted.id))
    assert client.get('/api/v1/alerts').json()['issues'] == []
    # A future timestamp is not claimed to have happened within the last day.
    with sqlite3.connect(database) as db:
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(timespec='microseconds').replace('+00:00', 'Z')
        db.execute('UPDATE generation_jobs SET updated_at=? WHERE id=?', (future, job.id))
    assert client.get('/api/v1/alerts').json()['issues'] == []
    engine.dispose()


def test_disk_thresholds_and_unknown_are_distinct(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setattr(alerts, 'gpu_conditions', lambda *_: ('unknown', None, None))
    for available, expected in [(alerts.GIB, None), (alerts.GIB - 1, 'warning'), (256 * alerts.MIB, 'warning'), (256 * alerts.MIB - 1, 'critical')]:
        monkeypatch.setattr(alerts, 'disk_available', lambda: available)
        issue = next((row for row in client.get('/api/v1/alerts').json()['issues'] if row['key'] == 'disk'), None)
        assert (issue['severity'] if issue else None) == expected
    monkeypatch.setattr(alerts, 'disk_available', lambda: None)
    snapshot = client.get('/api/v1/alerts').json()
    assert snapshot['checks']['disk'] == 'unknown' and not any(issue['key'] == 'disk' for issue in snapshot['issues'])
    engine.dispose()


def test_disk_unavailable_does_not_fabricate_zero(monkeypatch):
    def fail(_):
        raise OSError('device unavailable')
    monkeypatch.setattr(alerts.shutil, 'disk_usage', fail)
    assert alerts.disk_available() is None


def test_disk_uses_cross_platform_available_space(tmp_path, monkeypatch):
    monkeypatch.setattr(alerts, 'default_database_path', lambda: tmp_path / 'newsrs.sqlite3')
    monkeypatch.setattr(alerts.shutil, 'disk_usage', lambda path: SimpleNamespace(free=123456) if path == tmp_path else None)
    assert alerts.disk_available() == 123456


def test_gpu_thresholds_partial_data_and_recovery(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setattr(alerts, 'disk_available', lambda: 5 * alerts.GIB)
    current = {'observed_at': datetime.now(timezone.utc).isoformat(), 'gpu': {'devices': []}}
    monkeypatch.setattr(alerts.metrics_collector, 'get', lambda: current)
    for devices, status, severity, count in [
        ([], 'unknown', None, None),
        ([{'temperature_celsius': None}], 'unknown', None, None),
        ([{'temperature_celsius': 84.9}], 'available', None, None),
        ([{'temperature_celsius': 85}], 'available', 'warning', 1),
        ([{'temperature_celsius': 94.9}], 'available', 'warning', 1),
        ([{'temperature_celsius': 95}, {'temperature_celsius': 90}], 'available', 'critical', 2),
        ([{'temperature_celsius': 90}, {'temperature_celsius': None}], 'partial', 'warning', 1),
        ([{'temperature_celsius': 60}, {'temperature_celsius': None}], 'partial', None, None),
        ([{'temperature_celsius': float('nan')}], 'unknown', None, None),
        ([{'temperature_celsius': 20}], 'available', None, None),
    ]:
        current['gpu']['devices'] = devices
        snapshot = client.get('/api/v1/alerts').json()
        assert snapshot['checks']['gpu'] == status
        issue = next((item for item in snapshot['issues'] if item['key'] == 'gpu_temperature'), None)
        assert (issue['severity'] if issue else None) == severity
        assert (issue['count'] if issue else None) == count
        if status != 'unknown': assert snapshot['gpu_observed_at'] == current['observed_at']
    current['observed_at'] = 'private-secret-invalid-time'
    result = client.get('/api/v1/alerts')
    assert result.json()['checks']['gpu'] == 'unknown' and 'private-secret' not in result.text
    engine.dispose()


def test_stale_or_future_direct_gpu_sample_is_unknown_without_hiding_disk(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setattr(alerts, 'disk_available', lambda: 200 * alerts.MIB)
    current={'gpu':{'devices':[{'temperature_celsius':95}]}}
    monkeypatch.setattr(alerts.metrics_collector,'get',lambda:current)
    for delta in (timedelta(minutes=-5), timedelta(minutes=5)):
        current['observed_at']=(datetime.now(timezone.utc)+delta).isoformat()
        response=client.get('/api/v1/alerts').json()
        assert response['checks']['gpu']=='unknown' and response['gpu_observed_at'] is None
        assert [item['key'] for item in response['issues']]==['disk']
    current['observed_at']=datetime.now(timezone.utc).isoformat()
    response=client.get('/api/v1/alerts').json()
    assert response['checks']['gpu']=='available'
    assert {item['key'] for item in response['issues']}=={'disk','gpu_temperature'}
    engine.dispose()


def test_gpu_monitor_failure_does_not_hide_disk_or_report_gpu_healthy(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setattr(alerts, 'disk_available', lambda: 200 * alerts.MIB)
    def failed(): raise OSError('sensitive-driver-error')
    monkeypatch.setattr(alerts.metrics_collector, 'get', failed)
    response = client.get('/api/v1/alerts')
    assert response.status_code == 200 and 'sensitive-driver-error' not in response.text
    assert response.json()['checks']['gpu'] == 'unknown'
    assert response.json()['issues'][0]['key'] == 'disk' and response.json()['issues'][0]['severity'] == 'critical'
    engine.dispose()


def test_custom_thresholds_validate_conflicts_and_change_live_evaluation(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setattr(alerts, 'disk_available', lambda: 600 * alerts.MIB)
    now = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(alerts.metrics_collector, 'get', lambda: {'observed_at': now, 'gpu': {'devices': [{'temperature_celsius': 75}]}})
    defaults = client.get('/api/v1/alert-thresholds').json()
    assert defaults == {'revision': 0, 'disk_warning_mib': 1024, 'disk_critical_mib': 256, 'gpu_warning_c': 85, 'gpu_critical_c': 95}
    config = {'revision': 0, 'disk_warning_mib': 700, 'disk_critical_mib': 650, 'gpu_warning_c': 70, 'gpu_critical_c': 80}
    response = client.put('/api/v1/alert-thresholds', json=config)
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    saved = response.json(); assert saved == {**config, 'revision': 1}
    snapshot = client.get('/api/v1/alerts').json()
    assert snapshot['thresholds'] == saved
    assert {item['key']: item['severity'] for item in snapshot['issues']} == {'disk': 'critical', 'gpu_temperature': 'warning'}
    assert client.put('/api/v1/alert-thresholds', json=config).status_code == 409
    assert client.get('/api/v1/alert-thresholds').json() == saved
    for invalid in ({**saved, 'disk_critical_mib': 700}, {**saved, 'gpu_critical_c': 70}, {**saved, 'gpu_warning_c': True}, {**saved, 'disk_warning_mib': 1048577}, {**saved, 'extra': 'secret'}):
        assert client.put('/api/v1/alert-thresholds', json=invalid).status_code == 422
    assert client.get('/api/v1/alert-thresholds').json() == saved
    engine.dispose()


def test_thresholds_survive_backup_and_legacy_restore_uses_defaults(tmp_path, monkeypatch):
    from newsrs import backup_bundle
    from test_access_events import _downgrade
    import pytest
    database, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    values = {'revision': 0, 'disk_warning_mib': 2048, 'disk_critical_mib': 128, 'gpu_warning_c': 75, 'gpu_critical_c': 90}
    assert client.put('/api/v1/alert-thresholds', json=values).status_code == 200
    archive = tmp_path / 'with-settings.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT revision,disk_warning_mib,disk_critical_mib,gpu_warning_c,gpu_critical_c FROM alert_thresholds').fetchall() == [(1, 2048, 128, 75, 90)]
    with pytest.raises(RuntimeError, match='configured alert thresholds'):
        _downgrade(database, '0041_access_events')
    engine.dispose()
    other = tmp_path / 'older'; other.mkdir(); legacy = other / 'newsrs.sqlite3'
    from newsrs.migrate import upgrade_database
    upgrade_database(legacy); _downgrade(legacy, '0041_access_events')
    old_archive = tmp_path / 'old.zip'; backup_bundle.create_backup(other, old_archive, source_schema='0041_access_events')
    restored_old = tmp_path / 'restored-old'; backup_bundle.restore_backup(old_archive, restored_old)
    with sqlite3.connect(restored_old / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM alert_thresholds').fetchone() == (0,)
        assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (backup_bundle.SCHEMA,)


def test_concurrent_threshold_updates_cannot_overwrite_each_other(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    defaults = client.get('/api/v1/alert-thresholds').json()
    variants = [{**defaults, 'disk_warning_mib': 2048}, {**defaults, 'disk_warning_mib': 4096}]
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda body: client.put('/api/v1/alert-thresholds', json=body).status_code, variants))
    assert sorted(statuses) == [200, 409]
    final = client.get('/api/v1/alert-thresholds').json()
    assert final['revision'] == 1 and final['disk_warning_mib'] in (2048, 4096)
    engine.dispose()
