from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
import time

import pytest

from newsrs import alerts, music_watch_gpu as gpu, system_metrics


CSV = '0, NVIDIA Test, 35, 512, 8192, 52\n'


@pytest.fixture
def active(tmp_path):
    fd = os.open(tmp_path / '.music-watch.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    token = 'a' * 32; os.write(fd, token.encode())
    try: yield tmp_path, fd, token
    finally: os.close(fd)


def write_value(root, token, **updates):
    data = {'instance': token, 'monotonic': time.monotonic(), 'observed_at': datetime.now(timezone.utc).isoformat(), 'csv': CSV}
    data.update(updates)
    path = root / gpu.FILE; path.write_text(json.dumps(data)); path.chmod(0o600)
    return path


def test_sample_is_private_and_only_available_while_watcher_holds_lock(active, monkeypatch):
    root, fd, token = active
    monkeypatch.setattr(system_metrics, 'read_gpu_csv', lambda: CSV)
    gpu.sample(root, token)
    path = root / gpu.FILE
    assert path.stat().st_mode & 0o077 == 0
    observation = gpu.observe_gpu(root)
    assert observation['devices'][0]['name'] == 'NVIDIA Test'
    assert observation['devices'][0]['memory_used_bytes'] == 512 * 1024**2
    assert token not in json.dumps(observation)
    fcntl.flock(fd, fcntl.LOCK_UN)
    assert gpu.observe_gpu(root) is None


@pytest.mark.parametrize('changes', [
    {'instance': 'b' * 32}, {'monotonic': True}, {'monotonic': -10},
    {'monotonic': 10**20}, {'observed_at': '2020-01-01T00:00:00+00:00'},
    {'observed_at': '2026-01-01T00:00:00'}, {'csv': 'invalid'}, {'csv': None},
    {'csv': '0, GPU, 20, 10, 20, 30\n0, duplicate, 20, 10, 20, 30'},
    {'unexpected': 'x'},
])
def test_stale_or_untrusted_measurements_are_never_used(active, changes):
    root, _, token = active
    write_value(root, token, **changes)
    assert gpu.observe_gpu(root) is None


def test_bad_files_and_symlinks_are_not_followed_or_blocked(active, tmp_path):
    root, _, token = active
    target = tmp_path / 'important'; target.write_text('keep')
    path = root / gpu.FILE; path.symlink_to(target)
    assert gpu.observe_gpu(root) is None
    path.unlink(); os.mkfifo(path, 0o600)
    assert gpu.observe_gpu(root) is None
    path.unlink(); write_value(root, token); path.chmod(0o644)
    assert gpu.observe_gpu(root) is None
    assert target.read_text() == 'keep'


def test_hardlinked_observation_is_rejected_and_sample_replaces_only_its_link(active, monkeypatch):
    root, _, token = active
    target = root / 'keep'; target.write_text('original'); target.chmod(0o600)
    os.link(target, root / gpu.FILE)
    assert gpu.observe_gpu(root) is None
    monkeypatch.setattr(system_metrics, 'read_gpu_csv', lambda: CSV)
    gpu.sample(root, token)
    assert target.read_text() == 'original' and target.stat().st_nlink == 1
    assert gpu.observe_gpu(root)['devices'][0]['name'] == 'NVIDIA Test'


def test_old_instance_and_insecure_data_directory_are_not_accepted(active):
    root, fd, token = active
    write_value(root, token)
    os.ftruncate(fd, 0); os.lseek(fd, 0, os.SEEK_SET); os.write(fd, b'b' * 32)
    assert gpu.observe_gpu(root) is None
    write_value(root, 'b' * 32)
    root.chmod(0o755)
    try: assert gpu.observe_gpu(root) is None
    finally: root.chmod(0o700)


def test_failed_sensor_cannot_leave_apparently_fresh_old_value(active, monkeypatch):
    root, _, token = active
    monkeypatch.setattr(system_metrics, 'read_gpu_csv', lambda: CSV)
    gpu.sample(root, token); assert gpu.observe_gpu(root) is not None
    monkeypatch.setattr(system_metrics, 'read_gpu_csv', lambda: None)
    gpu.sample(root, token); assert gpu.observe_gpu(root) is None


def test_reporter_failure_does_not_stop_music_observer_loop(active, monkeypatch):
    root, _, token = active
    class Stop:
        def __init__(self): self.stopped = False
        def is_set(self): return self.stopped
        def wait(self, seconds): self.stopped = True; return True
    def failure(): raise RuntimeError('GPU unavailable')
    monkeypatch.setattr(system_metrics, 'read_gpu_csv', failure)
    gpu.run(root, token, Stop())
    assert not (root / gpu.FILE).exists()


def test_watcher_starts_when_optional_sensor_thread_cannot_start(tmp_path, monkeypatch):
    from newsrs import music_watch
    (tmp_path / 'newsrs.sqlite3').touch()
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(music_watch.sys, 'argv', ['newsrs.music_watch', '--run'])
    class ThreadFailure:
        def __init__(self, **_kwargs): pass
        def start(self): raise RuntimeError('thread limit')
    monkeypatch.setattr(music_watch.threading, 'Thread', ThreadFailure)
    calls = []
    monkeypatch.setattr(music_watch, 'watch', lambda *_args: calls.append(True))
    assert music_watch.main() == 0 and calls == [True]


def test_expired_host_gpu_is_not_accepted_by_alerts_or_cache(monkeypatch):
    old = (datetime.now(timezone.utc) - timedelta(seconds=gpu.MAX_AGE + 1)).isoformat()
    current = {'observed_at': datetime.now(timezone.utc).isoformat(),
               'gpu': {'devices': [{'temperature_celsius': 98}], 'observed_at': old}}
    monkeypatch.setattr(alerts.metrics_collector, 'get', lambda: current)
    assert alerts.gpu_conditions() == ('unknown', None, None)
    assert system_metrics._host_gpu_stale(current)
    current['gpu']['observed_at'] = datetime.now(timezone.utc).isoformat()
    assert alerts.gpu_conditions()[0] == 'available'
    assert alerts.gpu_conditions()[2]['severity'] == 'critical'
    assert not system_metrics._host_gpu_stale(current)


def test_flatpak_uses_external_sample_only_when_direct_gpu_is_unavailable(tmp_path, monkeypatch):
    from newsrs import db
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr(db, 'default_database_path', lambda: tmp_path / 'newsrs.sqlite3')
    monkeypatch.setattr(system_metrics.Path, 'is_file', lambda path: str(path) == '/.flatpak-info')
    monkeypatch.setattr(system_metrics, 'read_gpus', lambda: None)
    monkeypatch.setattr(system_metrics, '_read', lambda *_: None)
    monkeypatch.setattr(system_metrics, 'read_thermal', lambda: (None, False))
    monkeypatch.setattr(system_metrics.time, 'sleep', lambda _: None)
    observed = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(gpu, 'observe_gpu', lambda root: {'devices': [{'index': 0, 'name': 'test'}], 'observed_at': observed})
    result = system_metrics.collect()
    assert result['gpu']['devices'][0]['name'] == 'test'
    assert result['gpu']['observed_at'] == observed and 'hudební dohled' in result['gpu']['source']
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'local')
    assert system_metrics.collect()['gpu'] == {'devices': None, 'source': 'nvidia-smi'}
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr(system_metrics, 'read_gpus', lambda: [{'index': 0, 'name': 'direct'}])
    assert system_metrics.collect()['gpu'] == {'devices': [{'index': 0, 'name': 'direct'}], 'source': 'nvidia-smi'}


def test_cached_host_measurement_is_invalidated_when_watcher_stops(monkeypatch):
    collector = system_metrics.Collector()
    collector._cached = {'gpu': {'devices': [{'name': 'old'}], 'observed_at': datetime.now(timezone.utc).isoformat()}}
    collector._last = time.monotonic()
    monkeypatch.setattr(system_metrics, '_host_gpu_unavailable', lambda _: True)
    monkeypatch.setattr(system_metrics, 'collect', lambda: {'gpu': {'devices': None}})
    assert collector.get()['gpu']['devices'] is None


def test_real_lock_loss_invalidates_cached_sample(active, monkeypatch):
    from newsrs import db
    root, fd, token = active
    write_value(root, token)
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr(db, 'default_database_path', lambda: root / 'newsrs.sqlite3')
    monkeypatch.setattr(system_metrics.Path, 'is_file', lambda path: str(path) == '/.flatpak-info')
    observation = gpu.observe_gpu(root)
    collector = system_metrics.Collector()
    collector._cached = {'gpu': observation}; collector._last = time.monotonic()
    assert collector.get()['gpu']['devices'][0]['name'] == 'NVIDIA Test'
    fcntl.flock(fd, fcntl.LOCK_UN)
    monkeypatch.setattr(system_metrics, 'collect', lambda: {'gpu': {'devices': None}})
    assert collector.get()['gpu']['devices'] is None
