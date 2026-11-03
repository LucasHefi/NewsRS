import json
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest


PROBES = Path(__file__).resolve().parents[2] / 'tools' / 'probes'


def test_historical_obs_launchers_refuse_to_run(tmp_path):
    for script in ('obs_integration_smoke.py', 'obs_flatpak_smoke.py', 'obs_yue_concurrency.py'):
        result = subprocess.run([sys.executable, str(PROBES / script), str(tmp_path / 'not-used')],
                                cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert 'isolation must be proven' in result.stderr
        assert list(tmp_path.iterdir()) == []


def test_websocket_probe_rejects_mutations_before_connection(tmp_path):
    for unsafe in ({'test_vst_path': '/tmp/fake'}, {'test_record_directory': '/tmp/fake'}, {'test_record_directory': None}):
        data = {'port': 0, 'password': 'not-a-real-secret', **unsafe}
        result = subprocess.run([sys.executable, str(PROBES / 'obs_websocket_probe.py')], input=json.dumps(data),
                                cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert 'mutation probes disabled' in result.stderr and 'not-a-real-secret' not in result.stderr
        assert list(tmp_path.iterdir()) == []


def test_vst3_internal_processes_refuse_default_jack(tmp_path, monkeypatch):
    for key in ('JACK_DEFAULT_SERVER', 'JACK_NO_START_SERVER', 'NEWSRS_TEST_ROOT', 'NEWSRS_TEST_HOST_PIDFILE'):
        monkeypatch.delenv(key, raising=False)
    for command in ('host', 'measure'):
        result = subprocess.run([sys.executable, str(PROBES / 'vst3_dummy_recovery.py'), command],
                                cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert 'isolated named JACK server' in result.stderr
        assert list(tmp_path.iterdir()) == []


def test_vst3_test_server_timeout_rejects_out_of_range_before_start(tmp_path):
    for value in ('99', '2001'):
        result = subprocess.run([sys.executable, str(PROBES / 'vst3_dummy_recovery.py'), '--root', str(tmp_path),
                                 '--jack-timeout-ms', value, '--control-live-host'],
                                cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert list(tmp_path.iterdir()) == []


def test_vst3_preconnected_and_live_control_cannot_be_combined(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'vst3_dummy_recovery.py'), '--root', str(tmp_path),
                             '--preconnected-dry', '--control-live-host'],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert 'requires the crash experiment' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_vst3_automatic_switch_requires_explicit_isolated_scenario(tmp_path):
    for arguments in (['--auto-dry'], ['--auto-dry', '--preconnected-dry', '--delay-ms', '1'],
                      ['--auto-dry', '--preconnected-dry', '--control-live-host']):
        result = subprocess.run([sys.executable, str(PROBES / 'vst3_dummy_recovery.py'), '--root', str(tmp_path),
                                 *arguments], cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(not hasattr(os, 'pidfd_open'), reason='Linux pidfd required')
def test_vst3_exit_watcher_distinguishes_live_exit_and_cancel():
    spec = importlib.util.spec_from_file_location('vst_recovery_probe', PROBES / 'vst3_dummy_recovery.py')
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    for cancel in (False, True):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'])
        fd = os.pidfd_open(child.pid)
        stop, detected = threading.Event(), threading.Event()
        watcher = threading.Thread(target=probe.watch_exit, args=(fd, detected.set, stop))
        watcher.start()
        try:
            assert not detected.wait(.15)
            if cancel:
                stop.set()
                watcher.join(timeout=2)
                assert not watcher.is_alive()
            child.terminate()
            child.wait(timeout=2)
            if cancel:
                assert not detected.is_set()
            else:
                assert detected.wait(2)
        finally:
            stop.set()
            watcher.join(timeout=2)
            if child.poll() is None:
                child.kill()
                child.wait(timeout=2)
            os.close(fd)


def test_flatpak_isolation_probe_cannot_take_a_command(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'flatpak_obs_isolation_check.py'), 'obs'],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert 'cannot start OBS' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_flatpak_virtual_display_child_requires_xvfb(tmp_path, monkeypatch):
    monkeypatch.delenv('XAUTHORITY', raising=False)
    result = subprocess.run([sys.executable, str(PROBES / 'flatpak_obs_isolation_check.py'), '--_virtual-display-child'],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert 'must be started by xvfb-run' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_flatpak_isolation_probe_checks_failures_and_fixed_command(tmp_path, monkeypatch, capsys):
    path = PROBES / 'flatpak_obs_isolation_check.py'
    spec = importlib.util.spec_from_file_location('flatpak_isolation_probe', path)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    for profile in (tmp_path / '.config/obs-studio', tmp_path / '.var/app/com.obsproject.Studio/config/obs-studio'):
        profile.mkdir(parents=True)
    for name in ('data', 'cache'):
        (tmp_path / '.var/app/com.obsproject.Studio' / name).mkdir()
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(sys, 'argv', [str(path)])
    mock_result = {'app_id': 'com.obsproject.Studio', 'test_config_is_requested': True,
                   'test_marker_readable': True, 'test_marker_writable': True,
                   'outside_test_secret_visible': False, 'outside_secret_visible_through_symlink': False,
                   'session_address_simple': True, 'ordinary_obs_profile_visible': False,
                   'flatpak_obs_profile_visible': False, 'document_portal_visible': False,
                   'display_present': False, 'session_bus_connectable': False,
                   'other_x_socket_count': 0, 'pipewire_socket_visible': False,
                   'system_bus_socket_visible': False, 'other_obs_profile_in_sandbox_home_visible': False,
                   'home_is_test_folder': True, 'runtime_is_test_folder': True,
                   'session_address_is_test_path': True, 'host_test_listener_reachable': False,
                   'host_abstract_socket_reachable': False, 'var_config_matches_host_app_config': False,
                   'synthetic_metadata_matches': True,
                   'var_data_matches_host_app_data': False, 'var_cache_matches_host_app_cache': False,
                   'var_obs_matches_host_profile': False,
                   'sandbox_child_loopback_works': True}

    def fake_run(command, **_kwargs):
        assert '--sandbox' in command and '--no-session-bus' in command
        assert '--command=python3' in command and '--unshare=network' in command
        assert command[command.index('--command=python3') + 1:][:4] == ['com.obsproject.Studio', '-I', '-S', '-c']
        shared = Path(next(arg.removeprefix('--filesystem=') for arg in command if arg.startswith('--filesystem=')))
        (shared / 'config/profile-marker.txt').write_text('newsrs-isolation-confirmed')
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(mock_result), stderr='')

    monkeypatch.setattr(probe.subprocess, 'run', fake_run)
    assert probe.main() == 0
    assert json.loads(capsys.readouterr().out)['pass'] is True
    for key, unsafe in [('session_bus_connectable', True), ('other_x_socket_count', 1),
                        ('pipewire_socket_visible', True), ('system_bus_socket_visible', True),
                        ('other_obs_profile_in_sandbox_home_visible', True),
                        ('home_is_test_folder', False), ('runtime_is_test_folder', False),
                        ('session_address_is_test_path', False), ('host_test_listener_reachable', True),
                        ('host_abstract_socket_reachable', True), ('var_config_matches_host_app_config', True),
                        ('synthetic_metadata_matches', False),
                        ('var_data_matches_host_app_data', True), ('var_cache_matches_host_app_cache', True),
                        ('var_obs_matches_host_profile', True), ('var_config_matches_host_app_config', None),
                        ('sandbox_child_loopback_works', False)]:
        original = mock_result[key]; mock_result[key] = unsafe
        assert probe.main() == 1, key
        assert json.loads(capsys.readouterr().out)['pass'] is False
        mock_result[key] = original
