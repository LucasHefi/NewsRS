from concurrent.futures import ThreadPoolExecutor
import importlib.util
import stat
import sys
from uuid import uuid4

import pytest

from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.dataset_selection import DatasetSelectionError, MARKER, configure_launcher, reset_to_original, select_dataset, selection_state
from newsrs.db import default_database_path
from test_job_queue import fixture_queue


@pytest.fixture
def restored(tmp_path, monkeypatch):
    monkeypatch.delenv('NEWSRS_BASE_DATA_DIR', raising=False)
    monkeypatch.delenv('NEWSRS_DATASET_SWITCH_LAUNCHER', raising=False)
    _, engine, _, _, client, *_ = fixture_queue(tmp_path, monkeypatch)
    archive = tmp_path / 'test-backup.zip'
    create_backup(tmp_path, archive)
    folder = tmp_path / 'restores'; folder.mkdir(mode=0o700)
    identifier = str(uuid4())
    restore_backup(archive, folder / identifier)
    assert client.post('/api/v1/feeds', json={'title': 'Jen v původních datech', 'url': 'https://other.example/rss'}).status_code == 201
    monkeypatch.setenv('NEWSRS_BASE_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('NEWSRS_DATASET_SWITCH_LAUNCHER', '1')
    yield tmp_path, identifier, client
    engine.dispose(); client.close()


def test_switch_only_after_new_launch_and_return_to_original(restored, monkeypatch):
    root, identifier, client = restored
    initial = client.get('/api/v1/backups/selection')
    assert initial.status_code == 200 and initial.headers['cache-control'] == 'private, no-store'
    assert initial.json() == {'supported': True, 'active': '', 'next': '', 'revision': None, 'active_directory': str(root)}
    chosen = client.post('/api/v1/backups/selection', json={'target': identifier, 'expected_revision': None})
    assert chosen.status_code == 200
    assert chosen.json()['active'] == '' and chosen.json()['next'] == f'restores/{identifier}'
    assert len(client.get('/api/v1/feeds').json()) == 2
    assert default_database_path() == root / 'newsrs.sqlite3'
    assert stat.S_IMODE((root / MARKER).stat().st_mode) == 0o600
    assert client.post('/api/v1/backups/selection', json={'target': 'original', 'expected_revision': None}).status_code == 409

    # The new process starts from the base directory and freezes the selection.
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(root))
    configure_launcher()
    assert default_database_path() == root / 'restores' / identifier / 'newsrs.sqlite3'
    assert len(client.get('/api/v1/feeds').json()) == 1
    active = selection_state()
    assert active['active'] == active['next'] == f'restores/{identifier}'
    assert active['active_directory'] == str(root / 'restores' / identifier)
    back = client.post('/api/v1/backups/selection', json={'target': 'original', 'expected_revision': active['revision']})
    assert back.status_code == 200 and back.json()['active'] != back.json()['next']
    assert len(client.get('/api/v1/feeds').json()) == 1
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(root))
    configure_launcher()
    assert default_database_path() == root / 'newsrs.sqlite3'
    assert len(client.get('/api/v1/feeds').json()) == 2


def test_concurrent_selection_and_cancel_are_fenced(restored):
    root, identifier, _ = restored
    def change(target):
        try:
            return select_dataset(target, None)
        except DatasetSelectionError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(change, (identifier, 'original')))
    assert sum(value is not None for value in outcomes) == 1
    state = selection_state()
    cancelled = select_dataset('current', state['revision'])
    assert cancelled['active'] == cancelled['next'] == ''
    assert default_database_path() == root / 'newsrs.sqlite3'


def test_uncertain_write_result_can_be_checked_without_switching_current_data(restored, monkeypatch):
    from newsrs import dataset_selection
    root, identifier, client = restored
    write = dataset_selection._write
    def write_then_fail(base, state):
        write(base, state)
        raise OSError('simulated sync failure after publication')
    monkeypatch.setattr(dataset_selection, '_write', write_then_fail)
    response = client.post('/api/v1/backups/selection', json={'target': identifier, 'expected_revision': None})
    assert response.status_code == 409
    assert 'obnovte stav' in response.json()['detail'].lower()
    state = client.get('/api/v1/backups/selection').json()
    assert state['active'] == '' and state['next'] == f'restores/{identifier}'
    assert default_database_path() == root / 'newsrs.sqlite3'


def test_nested_restore_switch_keeps_original_root(restored, monkeypatch):
    root, identifier, _ = restored
    select_dataset(identifier, None)
    configure_launcher()
    second_id = str(uuid4())
    second_parent = root / 'restores' / identifier / 'restores'; second_parent.mkdir(mode=0o700)
    restore_backup(root / 'test-backup.zip', second_parent / second_id)
    state = selection_state()
    selected = select_dataset(second_id, state['revision'])
    assert selected['next'] == f'restores/{identifier}/restores/{second_id}'
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(root))
    configure_launcher()
    assert default_database_path() == second_parent / second_id / 'newsrs.sqlite3'
    assert selection_state()['active'] == selected['next']


def test_refuses_untrusted_marker_and_unsafe_restore(restored, monkeypatch, tmp_path):
    root, identifier, client = restored
    assert client.post('/api/v1/backups/selection', json={'target': '../escape', 'expected_revision': None}).status_code == 409
    assert client.post('/api/v1/backups/selection', json={'target': str(uuid4()), 'expected_revision': None}).status_code == 409
    outside = tmp_path / 'outside'; outside.mkdir(mode=0o700)
    link_id = str(uuid4()); (root / 'restores' / link_id).symlink_to(outside, target_is_directory=True)
    assert client.post('/api/v1/backups/selection', json={'target': link_id, 'expected_revision': None}).status_code == 409
    marker = root / MARKER
    marker.write_text('{"version":1,"relative":"","relative":"restores/other","revision":"bad"}')
    marker.chmod(0o600)
    with pytest.raises(DatasetSelectionError):
        configure_launcher()
    assert default_database_path() == root / 'newsrs.sqlite3'
    marker.unlink(); marker.symlink_to(outside / 'never-write')
    assert client.get('/api/v1/backups/selection').status_code == 409
    assert not (outside / 'never-write').exists()
    reset_to_original()
    assert marker.is_file() and not marker.is_symlink()
    assert selection_state()['next'] == ''
    assert not (outside / 'never-write').exists()


def test_unconfigured_development_server_never_advertises_switch(restored, monkeypatch):
    _, identifier, client = restored
    monkeypatch.delenv('NEWSRS_DATASET_SWITCH_LAUNCHER')
    assert client.get('/api/v1/backups/selection').json()['supported'] is False
    assert client.post('/api/v1/backups/selection', json={'target': identifier, 'expected_revision': None}).status_code == 409


def test_existing_supported_old_restore_uses_normal_upgrade_path(restored, monkeypatch):
    from newsrs import desktop_launcher
    from test_desktop_upgrade import previous_database, read_revision
    root, _, _ = restored
    older_id = str(uuid4())
    older_dir = root / 'restores' / older_id; older_dir.mkdir(mode=0o700)
    path, _ = previous_database(older_dir, monkeypatch)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(root))
    selected = select_dataset(older_id, None)
    configure_launcher()
    assert default_database_path() == path and read_revision(path) == '0024_feed_conflict_records'
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *args, **kwargs: False)
    assert not desktop_launcher.prepare_database(path, allow_upgrade=True)
    assert read_revision(path) == '0024_feed_conflict_records'
    assert selected['next'] == f'restores/{older_id}'


def test_desktop_recovery_requires_confirmation_and_shared_lock(restored, monkeypatch, tmp_path):
    from newsrs import desktop_launcher
    from newsrs.app_lock import desktop_lock
    from newsrs.local_ui_error import LocalUIError
    root, identifier, _ = restored
    chosen = select_dataset(identifier, None)
    web = tmp_path / 'web'; web.mkdir(); (web / 'index.html').write_text('test')
    with desktop_lock(root / 'newsrs.sqlite3'):
        with pytest.raises(LocalUIError, match='už s touto databází běží'):
            desktop_launcher.run(web)
    assert default_database_path() == root / 'newsrs.sqlite3'
    (root / 'restores' / identifier / 'newsrs.sqlite3').unlink()
    dialogs = []
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *a, **k: dialogs.append(a) or False)
    monkeypatch.setattr(desktop_launcher, 'serve_web', lambda *_: pytest.fail('Unexpected launch'))
    assert desktop_launcher.run(web) == 0
    assert dialogs and selection_state()['revision'] == chosen['revision']
    monkeypatch.setattr(desktop_launcher, 'dialog', lambda *a, **k: True)
    monkeypatch.setattr(desktop_launcher, 'serve_web', lambda *_: 7)
    assert desktop_launcher.run(web) == 7
    assert default_database_path() == root / 'newsrs.sqlite3' and selection_state()['next'] == ''


def test_local_ui_explicit_recovery_uses_original_under_common_lock(restored, monkeypatch, tmp_path):
    from newsrs import local_ui
    import uvicorn
    root, identifier, _ = restored
    select_dataset(identifier, None)
    (root / 'restores' / identifier / 'newsrs.sqlite3').unlink()
    observed = []
    monkeypatch.setattr(local_ui, 'mount_web', lambda *_: None)
    monkeypatch.setattr(uvicorn, 'run', lambda *_a, **_k: observed.append(default_database_path()))
    monkeypatch.setattr(sys, 'argv', ['newsrs.local_ui', '--web-dir', str(tmp_path), '--use-original-data'])
    assert local_ui.main() == 0
    assert observed == [root / 'newsrs.sqlite3'] and selection_state()['next'] == ''


def test_flatpak_probe_rejects_unapproved_bundle_before_process(tmp_path, monkeypatch):
    from pathlib import Path
    probe_path = Path(__file__).resolve().parents[2] / 'tools/probes/flatpak_dataset_selection.py'
    spec = importlib.util.spec_from_file_location('flatpak_dataset_selection_probe', probe_path)
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    bundle = tmp_path / 'fixture.flatpak'; bundle.write_bytes(b'fixture')
    browser = tmp_path / 'browser'; browser.write_text('fixture')
    common = ['probe', '--bundle', str(bundle), '--expected-sha256', '0' * 64,
              '--expected-selection-sha256', '0' * 64, '--expected-launcher-sha256', '0' * 64,
              '--expected-backup-api-sha256', '0' * 64, '--expected-ui-sha256', '0' * 64, '--chromium', str(browser)]
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected process'))
    for suffix in ([], ['--run-disposable-browser']):
        monkeypatch.setattr(sys, 'argv', common + suffix)
        with pytest.raises(SystemExit) as error:
            probe.main()
        assert error.value.code == 2


def test_flatpak_probe_rejects_unverified_host_package_before_process(tmp_path, monkeypatch):
    import hashlib
    from pathlib import Path
    probe_path = Path(__file__).resolve().parents[2] / 'tools/probes/flatpak_dataset_selection.py'
    spec = importlib.util.spec_from_file_location('flatpak_dataset_selection_host_probe', probe_path)
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    bundle = tmp_path / 'fixture.flatpak'; bundle.write_bytes(b'fixture')
    host = tmp_path / 'fixture.deb'; host.write_bytes(b'host')
    browser = tmp_path / 'browser'; browser.write_text('fixture')
    common = ['probe', '--run-disposable-browser', '--bundle', str(bundle),
              '--expected-sha256', hashlib.sha256(b'fixture').hexdigest(),
              '--expected-selection-sha256', '0' * 64, '--expected-launcher-sha256', '0' * 64,
              '--expected-backup-api-sha256', '0' * 64, '--expected-ui-sha256', '0' * 64,
              '--chromium', str(browser), '--host-deb', str(host)]
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected process'))
    for suffix in ([], ['--expected-host-sha256', '0' * 64, '--expected-running-sha256', '0' * 64,
                        '--expected-worker-sha256', '0' * 64]):
        monkeypatch.setattr(sys, 'argv', common + suffix)
        with pytest.raises(SystemExit) as error:
            probe.main()
        assert error.value.code == 2
