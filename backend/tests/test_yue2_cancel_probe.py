"""Safety and phase detection for the opt-in real-YuE2 cancellation probe."""
import importlib.util
import os
from pathlib import Path
import signal
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'linux' or not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'),
                                reason='Linux pidfd signaling is required')


@pytest.fixture
def probe():
    path = Path(__file__).resolve().parents[2] / 'tools/probes/yue2_cancel_real_smoke.py'
    spec = importlib.util.spec_from_file_location('newsrs_yue2_cancel_probe', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_probe_never_starts_without_explicit_opt_in(probe, monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['probe'])
    monkeypatch.setattr(probe, 'trial', lambda *_: pytest.fail('Unexpected GPU test'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_stage_detection_rejects_stale_or_unfinished_log_lines(probe, tmp_path):
    job = '00000000-0000-4000-8000-000000000001'
    folder = tmp_path / 'music-staging' / f'{job}-synthetic'
    folder.mkdir(parents=True)
    log = folder / 'worker.log'
    log.write_bytes(b'[AR] Semantic 100/1125\n')
    assert probe.current_marker(tmp_path, job, 'semantic') == '[AR] Semantic 100/1125'
    assert probe.current_marker(tmp_path, job, 'nar') is None
    log.write_bytes(b'[AR] Semantic 100/1125\n[NAR] Step 2/64, 123 ms\n')
    assert probe.current_marker(tmp_path, job, 'semantic') is None
    assert probe.current_marker(tmp_path, job, 'nar') == '[NAR] Step 2/64,'
    log.write_bytes(log.read_bytes() + b'[NAR] Solved: 64 steps\n')
    assert probe.current_marker(tmp_path, job, 'nar') is None
    log.write_bytes(b'[NAR] Step 2/64,')
    assert probe.current_marker(tmp_path, job, 'nar') is None
    log.write_bytes(b'[NAR] Step 3/32, 10 ms\n')
    assert probe.current_marker(tmp_path, job, 'nar') is None


def test_unparseable_gpu_list_is_not_evidence_of_exit(probe, monkeypatch):
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: SimpleNamespace(stdout='123, N/A\n'))
    with pytest.raises(RuntimeError, match='GPU process list'):
        probe.gpu_processes()
