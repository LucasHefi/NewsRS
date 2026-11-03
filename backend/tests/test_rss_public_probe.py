"""Public RSS test must never access the network without an explicit option."""
import importlib.util
from pathlib import Path
import sys

import pytest


def test_public_probe_requires_opt_in_before_creating_database(monkeypatch):
    path = Path(__file__).resolve().parents[2] / 'tools/probes/rss_public_refresh.py'
    spec = importlib.util.spec_from_file_location('newsrs_public_rss_probe', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(sys, 'argv', [str(path)])
    monkeypatch.setattr(module.tempfile, 'TemporaryDirectory', lambda *a, **kw: pytest.fail('Unexpected public probe'))
    with pytest.raises(SystemExit) as error:
        module.main()
    assert error.value.code == 2
