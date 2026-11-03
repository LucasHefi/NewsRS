import fcntl
import json
import os
from pathlib import Path
import time

from newsrs.music_watch import Reporter
from newsrs.music_watch_status import observe
from test_job_queue import fixture_queue


def locked(root: Path):
    path = root / '.music-watch.lock'
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    token = 'a' * 32
    os.write(fd, token.encode())
    return fd, token


def test_recent_stale_unknown_and_released_lock(tmp_path):
    assert observe(tmp_path)['state'] == 'offline'
    fd, token = locked(tmp_path)
    try:
        assert observe(tmp_path)['state'] == 'unknown'
        report = Reporter(tmp_path, token)
        report('waiting')
        value = observe(tmp_path)
        assert value['state'] == 'recent' and value['phase'] == 'waiting' and value['age_seconds'] in (0, 1)
        report('working')
        assert observe(tmp_path)['phase'] == 'working'
        file = tmp_path / '.music-watch.status'
        old = {'instance': token, 'monotonic': time.monotonic() - 20, 'phase': 'working'}
        file.write_text(json.dumps(old))
        assert observe(tmp_path)['state'] == 'stale'
        old['monotonic'] = time.monotonic() + 20
        file.write_text(json.dumps(old))
        assert observe(tmp_path)['state'] == 'unknown'
        old['monotonic'] = time.monotonic(); old['instance'] = 'b' * 32
        file.write_text(json.dumps(old))
        assert observe(tmp_path)['state'] == 'unknown'
        file.write_text('not JSON')
        assert observe(tmp_path)['state'] == 'unknown'
    finally:
        os.close(fd)
    assert observe(tmp_path)['state'] == 'offline'


def test_untrusted_files_and_directories_are_unknown_and_never_followed(tmp_path):
    fd, token = locked(tmp_path)
    try:
        target = tmp_path / 'other'; target.write_text('unchanged')
        status = tmp_path / '.music-watch.status'; status.symlink_to(target)
        assert observe(tmp_path)['state'] == 'unknown'
        Reporter(tmp_path, token)('waiting')
        assert target.read_text() == 'unchanged' and not status.is_symlink()
        assert observe(tmp_path)['state'] == 'recent'
        status.chmod(0o644)
        assert observe(tmp_path)['state'] == 'unknown'
        status.chmod(0o600); tmp_path.chmod(0o755)
        assert observe(tmp_path)['state'] == 'unknown'
    finally:
        tmp_path.chmod(0o700)
        os.close(fd)


def test_report_write_failure_does_not_stop_worker(tmp_path):
    fd, token = locked(tmp_path)
    try:
        (tmp_path / '.music-watch.status').mkdir()
        Reporter(tmp_path, token)('waiting')
        assert observe(tmp_path)['state'] == 'unknown'
        assert not list(tmp_path.glob('.music-watch-status-*'))
    finally:
        os.close(fd)


def test_foreign_hardlinked_lock_is_unknown(tmp_path):
    source = tmp_path / 'other'; source.write_text('a' * 32); source.chmod(0o600)
    os.link(source, tmp_path / '.music-watch.lock')
    assert observe(tmp_path)['state'] == 'unknown'


def test_fifo_is_never_opened_as_a_blocking_status_source(tmp_path):
    os.mkfifo(tmp_path / '.music-watch.lock', 0o600)
    assert observe(tmp_path)['state'] == 'unknown'
    (tmp_path / '.music-watch.lock').unlink()
    fd, _ = locked(tmp_path)
    try:
        os.mkfifo(tmp_path / '.music-watch.status', 0o600)
        assert observe(tmp_path)['state'] == 'unknown'
    finally:
        os.close(fd)


def test_invalid_phase_and_boolean_clock_are_unknown(tmp_path):
    fd, token = locked(tmp_path)
    try:
        file = tmp_path / '.music-watch.status'
        file.write_text(json.dumps({'instance': token, 'monotonic': True, 'phase': 'working'}))
        file.chmod(0o600)
        assert observe(tmp_path)['state'] == 'unknown'
        file.write_text(json.dumps({'instance': token, 'monotonic': time.monotonic(), 'phase': 'invalid'}))
        assert observe(tmp_path)['state'] == 'unknown'
    finally:
        os.close(fd)


def test_runtime_reports_only_current_external_observation_without_identity(tmp_path, monkeypatch):
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    fd = None
    try:
        assert client.get('/api/v1/music/runtime').json()['external_worker']['state'] == 'offline'
        fd, token = locked(tmp_path)
        Reporter(tmp_path, token)('working')
        response = client.get('/api/v1/music/runtime')
        assert response.json()['external_worker']['state'] == 'recent'
        assert response.json()['external_worker']['phase'] == 'working'
        assert response.headers['cache-control'] == 'no-store'
        assert token not in response.text
        os.close(fd); fd = None
        assert client.get('/api/v1/music/runtime').json()['external_worker']['state'] == 'offline'
        monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'local')
        assert client.get('/api/v1/music/runtime').json()['external_worker'] is None
    finally:
        if fd is not None: os.close(fd)
        engine.dispose()
