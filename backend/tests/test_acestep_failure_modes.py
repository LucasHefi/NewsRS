"""Safety checks for the opt-in failure-mode experiment."""
import importlib.util
import os
from pathlib import Path
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith('linux') or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'),
    reason='Failure probe requires Linux pidfd signaling',
)


@pytest.fixture
def probe():
    path = Path(__file__).resolve().parents[2] / 'tools/probes/acestep_failure_modes.py'
    spec = importlib.util.spec_from_file_location('newsrs_acestep_failure_modes', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_refuses_without_opt_in_before_running(probe, tmp_path, monkeypatch):
    upstream = tmp_path / 'engine'; upstream.mkdir()
    monkeypatch.setattr(sys, 'argv', ['probe', '--upstream', str(upstream), '--output', str(tmp_path / 'out')])
    monkeypatch.setattr(probe, 'run', lambda *_args: pytest.fail('unexpected process'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_model_identity_requires_own_ancestry_and_probe_command(probe, monkeypatch):
    identities = {
        11:(20, 100, 'S', [b'/work/.venv/bin/python', b'/probe.py', b'cancel']),
        12:(99, 101, 'S', [b'/work/.venv/bin/python', b'/probe.py', b'cancel']),
        13:(20, 102, 'S', [b'/work/.venv/bin/python', b'/other.py']),
        20:(1, 103, 'S', [b'bash']),
        99:(1, 104, 'S', [b'bash']),
    }
    monkeypatch.setattr(probe, 'process_identity', identities.get)
    monkeypatch.setattr(probe, 'gpu_processes', lambda: [(12, 100), (13, 100), (11, 500)])
    assert probe.model_on_gpu(20) == (11, 100, 500)
    identities[11] = (20, 100, 'Z', [b'/work/.venv/bin/python', b'/probe.py'])
    assert probe.model_on_gpu(20) is None


def test_diffusion_marker_must_be_the_exact_cuda_stage(probe, tmp_path):
    log = tmp_path / 'run.log'
    assert not probe.diffusion_started(log)
    log.write_text('Starting generation; estimating diffusion progress')
    assert not probe.diffusion_started(log)
    log.write_text('DiT diffusion via PyTorch (cuda)...')
    assert probe.diffusion_started(log)


def test_unrecognized_gpu_process_row_does_not_count_as_absent(probe, monkeypatch):
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: SimpleNamespace(stdout='1234, N/A\n'))
    with pytest.raises(RuntimeError, match='GPU process list'):
        probe.gpu_processes()


def test_stopping_owned_group_does_not_stop_unrelated_process(probe):
    owned = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)
    unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)
    try:
        probe.stop_group(owned)
        assert owned.poll() is not None and owned.returncode != 0
        assert unrelated.poll() is None
    finally:
        probe.stop_group(owned)
        probe.stop_group(unrelated)


def test_pidfd_refuses_changed_identity_and_signals_only_verified_child(probe, monkeypatch):
    owned = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)
    unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], start_new_session=True)
    fd = None
    try:
        actual = probe.process_identity(owned.pid)
        assert actual is not None
        original = probe.process_identity
        def identity(pid):
            info = original(pid)
            if pid == owned.pid and info is not None:
                return info[:3] + ([b'/work/.venv/bin/python', b'/probe.py', b'cancel'],)
            return info
        monkeypatch.setattr(probe, 'process_identity', identity)
        with pytest.raises(RuntimeError, match='identity changed'):
            probe.signal_model(owned.pid, actual[1] + 1, os.getpid(), signal.SIGTERM)
        assert owned.poll() is None and unrelated.poll() is None
        fd = probe.signal_model(owned.pid, actual[1], os.getpid(), signal.SIGTERM)
        assert owned.wait(timeout=5) != 0
        assert unrelated.poll() is None
    finally:
        if fd is not None: os.close(fd)
        probe.stop_group(owned)
        probe.stop_group(unrelated)
