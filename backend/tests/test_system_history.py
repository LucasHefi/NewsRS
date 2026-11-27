from datetime import datetime, timedelta, timezone
import pytest
from newsrs.system_history import History, MAX_SAMPLES, RETENTION_SECONDS


def measurement(when, cpu=30, gpu=40):
    return {'observed_at': when.isoformat(), 'cpu': {'utilization_percent': cpu},
            'memory': {'values': {'total_bytes': 100, 'used_estimate_bytes': 50}},
            'gpu': {'devices': [{'utilization_percent': gpu}]}}


def test_history_retains_values_gaps_and_prunes():
    history = History()
    now = datetime(2026, 11, 13, tzinfo=timezone.utc)
    history.add(measurement(now), now)
    history.add(measurement(now + timedelta(seconds=30), cpu=None, gpu=999), now + timedelta(seconds=30))
    samples = history.read(now + timedelta(seconds=30))
    assert [x['cpu'] for x in samples] == [30, None]
    assert samples[0]['ram'] == 50 and samples[1]['gpu'] is None
    assert history.read(now + timedelta(seconds=RETENTION_SECONDS + 31)) == []


def test_history_is_bounded_rejects_stale_and_does_not_reorder():
    history = History()
    now = datetime(2026, 11, 13, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        history.add(measurement(now - timedelta(minutes=1)), now)
    for i in range(MAX_SAMPLES + 20):
        t = now + timedelta(seconds=i)
        history.add(measurement(t), t)
    assert len(history.read(t)) == MAX_SAMPLES
    history.add(measurement(now), now)
    assert len(history.read(t)) == MAX_SAMPLES
    assert history.read(t)[-1]['observed_at'] == t.isoformat()


def test_history_is_not_archived_or_restored_and_new_process_starts_empty(tmp_path, monkeypatch):
    """A live sample must not change the backup format or leak into a new process."""
    import os
    from pathlib import Path
    import sqlite3
    import subprocess
    import sys
    import zipfile

    from newsrs import system_history
    from newsrs.backup_bundle import create_backup, restore_backup
    from test_job_queue import fixture_queue

    data = tmp_path / 'data'
    data.mkdir(mode=0o700)
    _, engine, _, _, _, _, _, _, _ = fixture_queue(data, monkeypatch)
    try:
        live_history = History()
        monkeypatch.setattr(system_history, 'history', live_history)
        now = datetime.now(timezone.utc)
        live_history.add(measurement(now), now)
        assert len(live_history.read()) == 1

        archive = tmp_path / 'backup.zip'
        create_backup(data, archive)
        with zipfile.ZipFile(archive) as bundle:
            assert set(bundle.namelist()) == {'manifest.json', 'newsrs.sqlite3'}

        restored = tmp_path / 'restored'
        restore_backup(archive, restored)
        with sqlite3.connect(restored / 'newsrs.sqlite3') as database:
            assert database.execute('SELECT count(*) FROM feeds').fetchone()[0] == 1
            assert not any('history' in name and 'system' in name for (name,) in database.execute("SELECT name FROM sqlite_master WHERE type='table'"))

        environment = {**os.environ, 'NEWSRS_DATA_DIR': str(restored), 'PYTHONPATH': str(Path(__file__).parents[1])}
        result = subprocess.run([sys.executable, '-c', 'from newsrs.system_history import history; print(len(history.read()))'],
                                env=environment, check=True, capture_output=True, text=True, timeout=20)
        assert result.stdout.strip() == '0'
    finally:
        engine.dispose()
