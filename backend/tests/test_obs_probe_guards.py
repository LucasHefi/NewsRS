import json
import importlib.util
from pathlib import Path
import subprocess
import sys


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
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(sys, 'argv', [str(path)])
    mock_result = {'app_id': 'com.obsproject.Studio', 'test_config_is_requested': True,
                   'test_marker_readable': True, 'test_marker_writable': True,
                   'outside_test_secret_visible': False, 'outside_secret_visible_through_symlink': False,
                   'session_address_simple': True, 'ordinary_obs_profile_visible': False,
                   'flatpak_obs_profile_visible': False, 'document_portal_visible': False,
                   'display_present': False, 'session_bus_connectable': False}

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
    mock_result['session_bus_connectable'] = True
    assert probe.main() == 1
    assert json.loads(capsys.readouterr().out)['pass'] is False
