import importlib.util
from pathlib import Path

import pytest


def test_secret_service_probe_rejects_non_disposable_home_before_starting_daemon(tmp_path):
    path = Path(__file__).resolve().parents[2] / 'tools/probes/isolated_secret_service.py'
    spec = importlib.util.spec_from_file_location('isolated_secret_service_probe', path)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    with pytest.raises(RuntimeError, match='isolated'):
        probe.child(tmp_path)
