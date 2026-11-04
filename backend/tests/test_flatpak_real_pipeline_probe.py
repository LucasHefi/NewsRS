"""The real-feed GPU browser probe must be explicitly enabled and package-pinned."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.fixture
def probe(monkeypatch):
    directory = Path(__file__).resolve().parents[2] / 'tools/probes'
    monkeypatch.syspath_prepend(str(directory))
    spec = importlib.util.spec_from_file_location('flatpak_real_pipeline_probe', directory / 'flatpak_real_pipeline.py')
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def arguments(path):
    return ['probe', '--bundle', str(path), '--bundle-sha256', '0' * 64,
            '--deb', str(path), '--deb-sha256', '0' * 64, '--chromium', str(path),
            '--ollama-install', str(path), '--ollama-models', str(path), '--text-model', 'test']


def test_explicit_opt_in_precedes_file_or_process_access(probe, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, 'argv', arguments(tmp_path / 'missing'))
    monkeypatch.setattr(probe, 'checked', lambda *_: pytest.fail('Unexpected package access'))
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected process'))
    with pytest.raises(SystemExit) as error: probe.main()
    assert error.value.code == 2 and list(tmp_path.iterdir()) == []


def test_bad_package_hash_stops_before_process_launch(probe, monkeypatch, tmp_path):
    package = tmp_path / 'package'; package.write_bytes(b'not-the-pinned-package')
    monkeypatch.setattr(sys, 'argv', arguments(package) + ['--run-public-rss-gpu'])
    monkeypatch.setattr(probe.subprocess, 'Popen', lambda *_a, **_k: pytest.fail('Unexpected process'))
    monkeypatch.setattr(probe.subprocess, 'run', lambda *_a, **_k: pytest.fail('Unexpected process'))
    with pytest.raises(RuntimeError, match='hash mismatch'): probe.main()
    assert sorted(p.name for p in tmp_path.iterdir()) == ['package']
