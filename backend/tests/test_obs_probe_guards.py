import json
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest


PROBES = Path(__file__).resolve().parents[2] / 'tools' / 'probes'


def test_vst3_continuity_requires_constant_effect_before_opening_files(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'vst3_direct_obs.py'),
                             '--run-synthetic-obs', '--mode', 'bypass', '--observe-continuity',
                             '--bundle', 'absent', '--bundle-sha256', 'x', '--host', 'absent',
                             '--host-sha256', 'x', '--plugin', 'absent', '--plugin-sha256', 'x'],
                            cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    assert 'requires a continuously enabled effect' in result.stderr
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('extra,message', [
    (['--generated-audio', 'missing.wav'], 'requires its SHA-256'),
    (['--generated-audio', 'missing.wav', '--audio-sha256', '0'*64], 'standalone compressor'),
])
def test_generated_audio_vst3_rejects_invalid_scope_before_opening_files(tmp_path, extra, message):
    result = subprocess.run([sys.executable, str(PROBES / 'vst3_direct_obs.py'),
                             '--run-synthetic-obs', '--mode', 'bypass', '--bundle', 'absent',
                             '--bundle-sha256', 'x', '--host', 'absent', '--host-sha256', 'x',
                             '--plugin', 'absent', '--plugin-sha256', 'x', *extra],
                            cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode == 2 and message in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_obs_nvenc_rejects_duration_option_without_music(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'obs_nvenc_monitor.py'),
                             '--run-synthetic-nvenc', '--prevent-early-end'],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert 'requires the concurrent music probe' in result.stderr
    assert list(tmp_path.iterdir()) == []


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
    for key in ('JACK_DEFAULT_SERVER', 'JACK_NO_START_SERVER', 'NEWSRS_TEST_ROOT', 'NEWSRS_TEST_HOST_PIDFILE', 'NEWSRS_VST_ISOLATED'):
        monkeypatch.delenv(key, raising=False)
    for command in ('host', 'measure'):
        result = subprocess.run([sys.executable, str(PROBES / 'vst3_dummy_recovery.py'), command],
                                cwd=tmp_path, capture_output=True, text=True, timeout=5)
        assert result.returncode == 2
        assert 'isolated named JACK server' in result.stderr
        assert list(tmp_path.iterdir()) == []


def test_vst_probe_refuses_direct_start_outside_wrapper(tmp_path, monkeypatch):
    monkeypatch.delenv('NEWSRS_VST_ISOLATED', raising=False)
    result = subprocess.run([sys.executable, str(PROBES / 'vst3_dummy_recovery.py'), '--root', str(tmp_path), '--plugin', 'lsp-vst2-compressor'],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and 'Use vst_isolated_recovery.py' in result.stderr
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


@pytest.mark.parametrize('identity', [
    {'name': 'A.B Tester x2 Mono', 'type': 6, 'uniqueId': 1402510915},
    {'name': 'Compressor Stereo', 'type': 6, 'uniqueId': 123},
])
def test_vst_host_rejects_wrong_plugin_before_activation(tmp_path, monkeypatch, capsys, identity):
    spec = importlib.util.spec_from_file_location('vst_probe_identity', PROBES / 'vst3_dummy_recovery.py')
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    activated = []
    class FakeHost:
        def __init__(self, *_): pass
        def set_engine_option(self, *_): pass
        def engine_init(self, *_): return True
        def add_plugin(self, *_): return True
        def get_plugin_info(self, *_): return identity
        def set_active(self, *_): activated.append(True)
    fake = SimpleNamespace(CarlaHostDLL=FakeHost, BINARY_POSIX64=1, PLUGIN_VST2=5, PLUGIN_VST3=6,
                           ENGINE_OPTION_PATH_BINARIES=1, ENGINE_OPTION_PATH_RESOURCES=2)
    monkeypatch.setitem(sys.modules, 'carla_backend', fake)
    monkeypatch.setattr(sys, 'path', list(sys.path))
    monkeypatch.setattr(probe, 'require_virtual_display', lambda: None)
    monkeypatch.setattr(probe, 'ROOT', tmp_path)
    monkeypatch.setenv('NEWSRS_TEST_PLUGIN', 'lsp-vst3-compressor')
    with pytest.raises(RuntimeError, match='Unexpected plugin'): probe.host()
    assert not activated and capsys.readouterr().out == 'ERROR plugin_mismatch\n'


def test_vst_wrapper_enforces_sandbox_and_fixed_command(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('vst_probe_wrapper', PROBES / 'vst_isolated_recovery.py')
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    root = tmp_path / 'usr'; root.mkdir()
    monkeypatch.setattr(sys, 'argv', [str(PROBES / 'vst_isolated_recovery.py'), '--root', str(root), '--plugin', 'lsp-vst2-compressor'])
    calls = []
    class FakeProcess:
        def wait(self, timeout): assert timeout == 45; return 0
    def fake_popen(command, **kwargs):
        calls.append((command, kwargs)); return FakeProcess()
    monkeypatch.setattr(probe.subprocess, 'Popen', fake_popen)
    assert probe.main() == 0
    command, kwargs = calls[0]
    assert command[0] == 'bwrap' and '--unshare-all' in command and '--clearenv' in command
    assert ['--dev', '/dev'] == command[command.index('--dev'):command.index('--dev')+2]
    assert command[-7:] == ['/work/probe.py', '--root', '/work/deps', '--plugin', 'lsp-vst2-compressor', '--preconnected-dry', '--auto-dry']
    assert '--bind' not in command and kwargs['stdin'] == subprocess.DEVNULL and kwargs['start_new_session'] is True


def test_vst_wrapper_rejects_dependency_socket_and_escaping_symlink(tmp_path):
    import socket
    spec = importlib.util.spec_from_file_location('vst_probe_tree', PROBES / 'vst_isolated_recovery.py')
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    root = tmp_path / 'usr'; root.mkdir()
    (root / 'escape').symlink_to(tmp_path)
    with pytest.raises(ValueError, match='outside'): probe.checked_dependency_tree(root)
    (root / 'escape').unlink()
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(root / 'socket'))
        with pytest.raises(ValueError, match='unsafe'): probe.checked_dependency_tree(root)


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


@pytest.mark.skipif(not hasattr(os, 'eventfd') or not hasattr(os, 'pidfd_open'), reason='Linux eventfd and pidfd required')
@pytest.mark.parametrize('failure', ['stalled', 'exit'])
def test_vst3_heartbeat_watcher_distinguishes_stall_and_exit(failure):
    spec = importlib.util.spec_from_file_location('vst_heartbeat_probe', PROBES / 'vst3_dummy_recovery.py')
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'])
    pidfd = os.pidfd_open(child.pid); heartbeat = os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
    stop, ready, detected = threading.Event(), threading.Event(), threading.Event()
    reasons = []
    def failed(reason): reasons.append(reason); detected.set()
    watcher = threading.Thread(target=probe.watch_heartbeat, args=(heartbeat, pidfd, failed, stop, ready, .15))
    watcher.start()
    try:
        os.eventfd_write(heartbeat, 1)
        assert ready.wait(2) and not detected.is_set()
        if failure == 'exit':
            child.terminate(); child.wait(timeout=2)
        assert detected.wait(2) and reasons == [failure]
    finally:
        stop.set(); watcher.join(timeout=2)
        if child.poll() is None: child.kill(); child.wait(timeout=2)
        os.close(pidfd); os.close(heartbeat)


@pytest.mark.skipif(not hasattr(os, 'eventfd') or not hasattr(os, 'pidfd_open'), reason='Linux eventfd and pidfd required')
def test_vst3_heartbeat_watcher_does_not_trigger_on_regular_blocks():
    spec = importlib.util.spec_from_file_location('vst_heartbeat_live_probe', PROBES / 'vst3_dummy_recovery.py')
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'])
    pidfd = os.pidfd_open(child.pid); heartbeat = os.eventfd(0, os.EFD_CLOEXEC | os.EFD_NONBLOCK)
    stop, ready, detected = threading.Event(), threading.Event(), threading.Event()
    watcher = threading.Thread(target=probe.watch_heartbeat, args=(heartbeat, pidfd, lambda _: detected.set(), stop, ready, .15))
    watcher.start()
    try:
        for _ in range(20):
            os.eventfd_write(heartbeat, 1)
            assert not detected.wait(.02)
        assert ready.is_set() and not detected.is_set()
    finally:
        stop.set(); watcher.join(timeout=2)
        child.terminate(); child.wait(timeout=2)
        os.close(pidfd); os.close(heartbeat)


def test_flatpak_isolation_probe_cannot_take_a_command(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'flatpak_obs_isolation_check.py'), 'obs'],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert 'cannot start OBS' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_concurrent_gpu_obs_probe_needs_explicit_opt_in(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'obs_deb_yue_concurrency.py'),
        '--package', str(tmp_path / 'unused.deb'), '--expected-sha256', '0' * 64,
        '--engine-dir', str(tmp_path), '--model-dir', str(tmp_path)],
        cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and 'Explicit synthetic OBS recording' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_flatpak_concurrent_probe_needs_explicit_opt_in(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'obs_flatpak_bundle_concurrency.py'),
        '--bundle', str(tmp_path / 'unused.flatpak'), '--bundle-sha256', '0' * 64,
        '--deb', str(tmp_path / 'unused.deb'), '--deb-sha256', '0' * 64],
        cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and 'Explicit synthetic OBS recording' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_flatpak_broker_probe_needs_explicit_opt_in(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'obs_flatpak_broker_smoke.py'),
        '--bundle', str(tmp_path / 'unused.flatpak'), '--bundle-sha256', '0' * 64],
        cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and 'Explicit isolated OBS opt-in' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_flatpak_direct_probe_needs_explicit_opt_in(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'obs_flatpak_direct_smoke.py'),
        '--bundle', str(tmp_path / 'unused.flatpak'), '--bundle-sha256', '0' * 64],
        cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and 'Explicit isolated OBS opt-in' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_flatpak_direct_browser_probe_requires_explicit_existing_chromium(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'obs_flatpak_direct_smoke.py'),
        '--run-isolated-obs', '--browser-ui', '--bundle', str(tmp_path / 'unused.flatpak'), '--bundle-sha256', '0' * 64],
        cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and 'requires an absolute Chromium executable' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_vst_dialog_fixture_requires_browser_mode_before_start(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'obs_flatpak_direct_smoke.py'),
        '--run-isolated-obs', '--browser-vst-dialog', '--bundle', str(tmp_path / 'unused.flatpak'), '--bundle-sha256', '0' * 64],
        cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and 'requires --browser-ui' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_vst_plugin_fixture_requires_explicit_dialog_mode_before_start(tmp_path):
    result = subprocess.run([sys.executable, str(PROBES / 'obs_flatpak_direct_smoke.py'),
        '--run-isolated-obs', '--load-vst-fixture', '--bundle', str(tmp_path / 'unused.flatpak'), '--bundle-sha256', '0' * 64],
        cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and 'requires --browser-vst-dialog' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_private_window_probe_rejects_unprotected_or_extra_display(tmp_path, monkeypatch):
    import socket
    spec = importlib.util.spec_from_file_location('flatpak_display_probe', PROBES / 'obs_flatpak_direct_smoke.py')
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *args, **kwargs: pytest.fail('Display probe started despite unsafe directory'))
    root = tmp_path / 'test'; root.mkdir(mode=0o700)
    shared = root / 'shared'; shared.mkdir(mode=0o700)
    x11 = root / 'x11'; x11.mkdir(mode=0o700)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(x11 / 'X87'))
        root.chmod(0o755)
        with pytest.raises(RuntimeError, match='Unexpected private test display'):
            probe.inspect_private_filter_window(shared)
        root.chmod(0o700)
        (x11 / 'X88').write_text('unexpected')
        with pytest.raises(RuntimeError, match='Unexpected private test display'):
            probe.inspect_private_filter_window(shared)


@pytest.mark.parametrize('browser_ui', [False, True])
def test_flatpak_direct_probe_aborts_when_negative_control_fails(tmp_path, monkeypatch, browser_ui):
    import hashlib
    script = PROBES / 'obs_flatpak_direct_smoke.py'
    spec = importlib.util.spec_from_file_location('flatpak_direct_probe', script)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    bundle = tmp_path / 'sample.flatpak'
    bundle.write_bytes(b'synthetic only')
    arguments = [str(script), '--run-isolated-obs', '--bundle', str(bundle),
                 '--bundle-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest()]
    if browser_ui:
        chromium = tmp_path / 'chromium'; chromium.write_bytes(b'synthetic')
        arguments += ['--browser-ui', '--chromium', str(chromium)]
    monkeypatch.setattr(sys, 'argv', arguments)
    monkeypatch.setattr(probe.subprocess, 'run',
                        lambda *args, **kwargs: SimpleNamespace(stdout='{"negative_control_pass":false}'))
    monkeypatch.setattr(probe.subprocess, 'Popen',
                        lambda *args, **kwargs: pytest.fail('OBS started despite failed isolation'))
    with pytest.raises(RuntimeError, match='Isolation negative control failed'):
        probe.main()


def test_flatpak_broker_probe_aborts_when_negative_control_fails(tmp_path, monkeypatch):
    import hashlib
    script = PROBES / 'obs_flatpak_broker_smoke.py'
    spec = importlib.util.spec_from_file_location('flatpak_broker_probe', script)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    bundle = tmp_path / 'sample.flatpak'
    bundle.write_bytes(b'synthetic only')
    monkeypatch.setattr(sys, 'argv', [str(script), '--run-isolated-obs', '--bundle', str(bundle),
                                     '--bundle-sha256', hashlib.sha256(bundle.read_bytes()).hexdigest()])
    monkeypatch.setattr(probe.subprocess, 'run',
                        lambda *args, **kwargs: SimpleNamespace(stdout='{"negative_control_pass":false}'))
    monkeypatch.setattr(probe.subprocess, 'Popen',
                        lambda *args, **kwargs: pytest.fail('OBS started despite failed isolation'))
    with pytest.raises(RuntimeError, match='Isolation negative control failed'):
        probe.main()


def test_flatpak_concurrent_probe_stops_before_launch_when_isolation_control_fails(monkeypatch):
    monkeypatch.syspath_prepend(str(PROBES))
    spec = importlib.util.spec_from_file_location('flatpak_concurrency_probe',
                                                   PROBES / 'obs_flatpak_bundle_concurrency.py')
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    monkeypatch.setattr(sys, 'argv', ['probe', '--run-synthetic-concurrency',
        '--bundle', '/unused.flatpak', '--bundle-sha256', '0' * 64,
        '--deb', '/unused.deb', '--deb-sha256', '0' * 64])
    monkeypatch.setattr(probe.subprocess, 'run',
                        lambda *args, **kwargs: SimpleNamespace(stdout='{"negative_control_pass":false}'))
    monkeypatch.setattr(probe.subprocess, 'Popen',
                        lambda *args, **kwargs: pytest.fail('A child was launched despite failed isolation'))
    with pytest.raises(RuntimeError, match='Isolation negative control failed'):
        probe.main()


def test_vst3_sdk_realtime_requires_opt_in(tmp_path):
    result = subprocess.run(['/bin/sh', str(PROBES / 'vst3_sdk_realtime.sh')],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and '--run-synthetic-vst3' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_vst3_sdk_state_requires_opt_in(tmp_path):
    result = subprocess.run(['/bin/sh', str(PROBES / 'vst3_sdk_state.sh')],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and '--run-synthetic-vst3-state' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_vst3_sdk_jack_recovery_requires_opt_in(tmp_path):
    result = subprocess.run(['/bin/sh', str(PROBES / 'vst3_sdk_jack_recovery.sh')],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2 and '--run-synthetic-vst3-recovery' in result.stderr
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(('script_name', 'flag'), [
    ('vst3_sdk_realtime.sh', '--run-synthetic-vst3'),
    ('vst3_sdk_jack_recovery.sh', '--run-synthetic-vst3-recovery'),
    ('vst3_sdk_state.sh', '--run-synthetic-vst3-state'),
])
def test_vst3_sdk_rejects_changed_archives_before_extraction(tmp_path, script_name, flag):
    import shutil
    probe_dir = tmp_path / 'tools/probes'; probe_dir.mkdir(parents=True)
    script = probe_dir / script_name
    shutil.copyfile(PROBES / script.name, script)
    archives = tmp_path / 'data/spikes/2026-11-03-vst3-selection'; archives.mkdir(parents=True)
    for name in ('juce.deb', 'juce-data.deb', 'lsp-vst3.deb'):
        (archives / name).write_bytes(b'wrong archive')
    result = subprocess.run(['/bin/sh', str(script), flag],
                            cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode != 0 and 'FAILED' in result.stderr
    assert sorted(path.name for path in archives.iterdir()) == ['juce-data.deb', 'juce.deb', 'lsp-vst3.deb']


def test_concurrency_process_ancestry_rejects_unrelated_and_cycles():
    spec = importlib.util.spec_from_file_location('concurrency_probe', PROBES / 'obs_deb_yue_concurrency.py')
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    tree = {10: (1, 'parent'), 11: (10, 'child'), 12: (11, 'yue-synth'),
            13: (1, 'yue-synth'), 14: (15, 'a'), 15: (14, 'b')}
    assert probe.is_descendant(12, 10, tree)
    assert not probe.is_descendant(13, 10, tree)
    assert not probe.is_descendant(14, 10, tree)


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
