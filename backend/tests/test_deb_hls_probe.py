"""The packaged HLS test is opt-in and checks the archive before extraction."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.fixture
def probe():
    path = Path(__file__).resolve().parents[2] / 'tools/probes/deb_hls_smoke.py'
    spec = importlib.util.spec_from_file_location('newsrs_deb_hls_probe', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('enabled', [False, True])
def test_rejects_unapproved_or_wrong_package_before_processes(probe, tmp_path, monkeypatch, enabled):
    package = tmp_path / 'archive.deb'; package.write_bytes(b'not the expected package')
    args = ['probe', '--package', str(package), '--expected-sha256', '0' * 64]
    if enabled: args.append('--run-synthetic-local')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected process'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2
