"""Do not launch the isolated package test without consent and pinned archives."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.mark.parametrize('enabled', [False, True])
def test_upgrade_probe_requires_opt_in_and_hashes(tmp_path, monkeypatch, enabled):
    path = Path(__file__).resolve().parents[2] / 'tools/probes/deb_upgrade_isolation.py'
    spec = importlib.util.spec_from_file_location('newsrs_deb_upgrade_probe', path)
    probe = importlib.util.module_from_spec(spec); spec.loader.exec_module(probe)
    archive = tmp_path / 'test.deb'; archive.write_bytes(b'wrong')
    args = ['probe', '--old', str(archive), '--new', str(archive), '--old-sha256', '0' * 64, '--new-sha256', '0' * 64]
    if enabled: args.append('--run-synthetic-dpkg')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(probe.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected process'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2
