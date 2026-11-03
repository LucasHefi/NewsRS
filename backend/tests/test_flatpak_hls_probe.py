"""The Flatpak HLS experiment must be explicitly enabled and pinned."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.fixture
def probe():
    path = Path(__file__).resolve().parents[2] / 'tools/probes/flatpak_hls_smoke.py'
    spec = importlib.util.spec_from_file_location('newsrs_flatpak_hls_probe', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('enabled', [False, True])
def test_no_process_before_consent_and_matching_hash(probe, tmp_path, monkeypatch, enabled):
    bundle = tmp_path / 'bundle.flatpak'
    bundle.write_bytes(b'unapproved')
    args = ['probe', '--bundle', str(bundle), '--expected-sha256', '0' * 64]
    if enabled: args.append('--run-synthetic-local')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected subprocess'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
