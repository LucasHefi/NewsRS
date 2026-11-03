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
    monkeypatch.setattr(alerts, 'gpu_conditions', lambda: ('unknown', None, None))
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
    monkeypatch.setattr(alerts, 'gpu_conditions', lambda: ('unknown', None, None))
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
    current = {'observed_at': '2026-11-03T10:00:00+00:00', 'gpu': {'devices': []}}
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
