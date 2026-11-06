import importlib.util
from pathlib import Path

import pytest


def test_child_refuses_directory_outside_disposable_test_root(tmp_path):
    probe_path = Path(__file__).resolve().parents[2] / 'tools/probes/model_atomic_recovery.py'
    spec = importlib.util.spec_from_file_location('model_atomic_recovery', probe_path)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    directory = tmp_path / 'before'
    directory.mkdir()
    with pytest.raises(RuntimeError, match='disposable'):
        probe.child(directory, 'before')
    assert list(directory.iterdir()) == []
