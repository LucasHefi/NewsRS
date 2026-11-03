"""The native VST3 fixture probe must be explicitly enabled and pinned."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.mark.parametrize('enabled', [False, True])
def test_no_compilation_without_opt_in_and_matching_host_hash(tmp_path, monkeypatch, enabled):
    path = Path(__file__).resolve().parents[2] / 'tools/probes/vst3_latency_fixture_smoke.py'
    spec = importlib.util.spec_from_file_location('newsrs_latency_fixture_probe', path)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    host = tmp_path / 'host'
    host.write_bytes(b'unapproved')
    args = ['probe', '--sdk-dir', str(tmp_path), '--host', str(host), '--host-sha256', '0' * 64]
    if enabled:
        args.append('--run-synthetic-vst3')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_kw: pytest.fail('Unexpected child process'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_kw: pytest.fail('Unexpected child process'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
