import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest

from newsrs import vst3_flatpak, vst3_snapshot_cleanup as cleanup
from newsrs.vst3_process import Vst3Error
from newsrs.vst3_snapshot import stage_vst3

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Flatpak uses Linux locks and directory descriptors')


@pytest.fixture
def setup(tmp_path, monkeypatch):
    data = tmp_path / 'data'; data.mkdir(mode=0o700)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    monkeypatch.setattr(vst3_flatpak, 'in_flatpak', lambda: True)
    host = tmp_path / 'host'; host.write_bytes(b'host'); host.chmod(0o700)
    plugin = tmp_path / 'source.vst3'; (plugin / 'Contents').mkdir(parents=True)
    (plugin / 'Contents' / 'effect.so').write_bytes(b'plugin')
    return data, host, plugin


def orphan(data, suffix='aaaaaaaa'):
    folder = data / ('newsrs-vst3-snapshot-' + suffix); folder.mkdir(mode=0o700)
    (folder / vst3_flatpak.MARKER).touch(mode=0o600)
    (folder / vst3_flatpak.MANAGED_MARKER).write_text('a' * 32)
    (folder / vst3_flatpak.MANAGED_MARKER).chmod(0o600)
    (folder / 'vst3-host').write_bytes(b'host')
    (folder / 'source.vst3').mkdir()
    (folder / 'source.vst3' / 'effect.so').write_bytes(b'plugin')
    (folder / 'source.vst3').chmod(0o500)
    return folder


def test_running_snapshot_and_parallel_backend_are_protected(setup):
    data, host, plugin = setup
    with stage_vst3(host, plugin) as staged:
        folder = staged['host'].parent
        assert cleanup.list_snapshots()['busy']
        with pytest.raises(vst3_flatpak.SnapshotBusy):
            cleanup.remove_snapshot(folder.name, (folder / vst3_flatpak.MANAGED_MARKER).read_text())
        with pytest.raises(Vst3Error, match='jiné|Jiné'):
            with stage_vst3(host, plugin): pass
        assert staged['host'].read_bytes() == b'host'
    assert not folder.exists()
    assert cleanup.list_snapshots()['items'] == []


def test_crashed_process_releases_lock_and_explicit_cleanup_preserves_inputs(setup):
    data, host, plugin = setup
    script = '''import sys,time
from newsrs import vst3_flatpak
from newsrs.vst3_snapshot import stage_vst3
vst3_flatpak.in_flatpak = lambda: True
with stage_vst3(sys.argv[1], sys.argv[2]) as result:
 print(result['host'].parent, flush=True)
 time.sleep(60)
'''
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    process = subprocess.Popen([sys.executable, '-c', script, str(host), str(plugin)], stdout=subprocess.PIPE, text=True, env=env)
    try:
        folder = Path(process.stdout.readline().strip())
        assert folder.parent == data and cleanup.list_snapshots()['busy']
        process.send_signal(signal.SIGKILL); process.wait(timeout=5)
        page = cleanup.list_snapshots(); assert not page['busy'] and len(page['items']) == 1
        item = page['items'][0]; assert item['state'] == 'ready' and item['name'] == folder.name
        with pytest.raises(cleanup.SnapshotUnsafe):
            cleanup.remove_snapshot(folder.name, 'b' * 32)
        assert folder.exists()
        cleanup.remove_snapshot(folder.name, item['token'])
        assert not folder.exists() and host.read_bytes() == b'host'
        assert (plugin / 'Contents' / 'effect.so').read_bytes() == b'plugin'
    finally:
        if process.poll() is None:
            process.kill(); process.wait(timeout=5)
        process.stdout.close()


def test_legacy_and_unrecognised_snapshots_require_manual_review(setup):
    data, _, _ = setup
    legacy = data / 'newsrs-vst3-snapshot-legacy00'; legacy.mkdir(mode=0o700)
    (legacy / vst3_flatpak.MARKER).touch(mode=0o600)
    (legacy / 'do-not-delete').write_text('important')
    page = cleanup.list_snapshots()
    assert page['items'] == [{'name': legacy.name, 'state': 'manual', 'token': None, 'size_bytes': None}]
    with pytest.raises((OSError, cleanup.SnapshotUnsafe)):
        cleanup.remove_snapshot(legacy.name, 'a' * 32)
    assert (legacy / 'do-not-delete').read_text() == 'important'


@pytest.mark.parametrize('unsafe', ['symlink', 'hardlink', 'unknown', 'marker-symlink', 'host-directory'])
def test_malformed_tree_is_never_deleted(setup, unsafe):
    data, _, _ = setup
    folder = orphan(data)
    outside = data / 'outside'; outside.write_text('keep')
    effect = folder / 'source.vst3' / 'effect.so'
    if unsafe in ('symlink', 'hardlink'):
        (folder / 'source.vst3').chmod(0o700); effect.unlink()
        if unsafe == 'symlink': effect.symlink_to(outside)
        else: os.link(outside, effect)
        (folder / 'source.vst3').chmod(0o500)
    elif unsafe == 'unknown': (folder / 'extra').write_text('keep')
    elif unsafe == 'marker-symlink':
        (folder / vst3_flatpak.MANAGED_MARKER).unlink()
        (folder / vst3_flatpak.MANAGED_MARKER).symlink_to(outside)
    else:
        (folder / 'vst3-host').unlink()
        (folder / 'vst3-host').mkdir()
        (folder / 'vst3-host' / 'keep').write_text('keep')
    item = cleanup.list_snapshots()['items'][0]
    assert item['state'] == 'manual'
    with pytest.raises((OSError, cleanup.SnapshotUnsafe)):
        cleanup.remove_snapshot(folder.name, 'a' * 32)
    assert folder.exists() and outside.read_text() == 'keep'


def test_safe_removal_handles_read_only_effect_directories(setup):
    data, _, _ = setup
    folder = orphan(data)
    sentinel = data / 'unrelated'; sentinel.write_text('keep')
    item = cleanup.list_snapshots()['items'][0]
    assert item['state'] == 'ready'
    cleanup.remove_snapshot(item['name'], item['token'])
    assert not folder.exists() and sentinel.read_text() == 'keep'


def test_http_requires_local_confirmed_matching_snapshot(setup):
    from fastapi.testclient import TestClient
    from newsrs.main import app
    data, _, _ = setup
    folder = orphan(data)
    client = TestClient(app, client=('127.0.0.1', 1234))
    remote = TestClient(app, client=('192.0.2.1', 1234))
    response = client.get('/api/v1/vst3/snapshots')
    assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
    item = response.json()['items'][0]
    path = '/api/v1/vst3/snapshots/' + folder.name + '/remove'
    assert remote.get('/api/v1/vst3/snapshots').status_code == 403
    assert remote.post(path, json={'confirmed': True, 'token': item['token']}).status_code == 403
    assert client.post(path, json={'confirmed': True, 'token': item['token']}, headers={'Origin': 'https://evil.invalid'}).status_code == 403
    assert client.post(path, json={'confirmed': False, 'token': item['token']}).status_code == 422
    assert client.post(path, json={'confirmed': True, 'token': 'b' * 32}).status_code == 409
    assert folder.exists()
    response = client.post(path, json={'confirmed': True, 'token': item['token']})
    assert response.status_code == 200 and response.json() == {'removed': folder.name}
    assert response.headers['cache-control'] == 'no-store' and not folder.exists()


def test_non_flatpak_never_inspects_user_data(setup, monkeypatch):
    data, _, _ = setup
    folder = orphan(data)
    monkeypatch.setattr(vst3_flatpak, 'in_flatpak', lambda: False)
    assert cleanup.list_snapshots() == {'supported': False, 'busy': False, 'items': [], 'truncated': False}
    with pytest.raises(cleanup.SnapshotUnsafe):
        cleanup.remove_snapshot(folder.name, 'a' * 32)
    assert folder.exists()


@pytest.mark.parametrize('link', ['symbolic', 'hard'])
def test_untrusted_registry_lock_does_not_touch_its_target(setup, link):
    data, host, plugin = setup
    target = data / 'do-not-touch'; target.write_text('keep'); target.chmod(0o600)
    lock = data / vst3_flatpak.REGISTRY_LOCK
    if link == 'symbolic': lock.symlink_to(target)
    else: os.link(target, lock)
    with pytest.raises(Vst3Error):
        with stage_vst3(host, plugin): pass
    with pytest.raises(OSError):
        cleanup.list_snapshots()
    assert target.read_text() == 'keep'
