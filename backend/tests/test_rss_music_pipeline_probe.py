"""The hardware probe must require an explicit opt-in before launching anything."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.mark.parametrize('with_hls', [False, True])
def test_pipeline_probe_refuses_to_start_without_opt_in(monkeypatch, tmp_path, with_hls):
    probe = Path(__file__).resolve().parents[2] / 'tools/probes/rss_music_pipeline.py'
    spec = importlib.util.spec_from_file_location('rss_music_pipeline_probe', probe)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    args = [str(probe), '--ollama-install', str(tmp_path), '--ollama-models', str(tmp_path), '--text-model', 'test']
    if with_hls:
        args.append('--test-hls')
    monkeypatch.setattr(sys, 'argv', args)
    monkeypatch.setattr(module.subprocess, 'Popen', lambda *a, **kw: pytest.fail('Probe launched a process'))
    with pytest.raises(SystemExit) as error:
        module.main()
    assert error.value.code == 2
