"""The packaged GPU probe must not start without explicit, pinned inputs."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.fixture
def probe():
    path = Path(__file__).resolve().parents[2] / 'tools/probes/deb_yue2_smoke.py'
    spec = importlib.util.spec_from_file_location('newsrs_deb_yue2_probe', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gpu_probe_requires_explicit_opt_in(probe, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['probe', '--package', str(tmp_path / 'missing.deb'),
        '--expected-sha256', '0' * 64, '--engine-dir', str(tmp_path), '--model-dir', str(tmp_path)])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected process'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


def test_gpu_probe_rejects_wrong_package_hash_before_extraction(probe, tmp_path, monkeypatch):
    package = tmp_path / 'wrong.deb'
    package.write_bytes(b'not the expected package')
    monkeypatch.setattr(sys, 'argv', ['probe', '--run-synthetic-gpu', '--package', str(package),
        '--expected-sha256', '0' * 64, '--engine-dir', str(tmp_path), '--model-dir', str(tmp_path)])
    monkeypatch.setattr(probe.subprocess, 'run', lambda *a, **kw: pytest.fail('Unexpected process'))
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
