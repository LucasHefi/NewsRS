"""The optional real-model comparison must require explicit consent to run."""
import importlib.util
from pathlib import Path
import sys

import pytest


def test_prompt_quality_requires_opt_in_before_starting_service(monkeypatch, tmp_path):
    probe = Path(__file__).resolve().parents[2] / 'tools/probes/prompt_quality.py'
    spec = importlib.util.spec_from_file_location('newsrs_prompt_quality_probe', probe)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(sys, 'argv', [str(probe), '--ollama-install', str(tmp_path), '--ollama-models', str(tmp_path), '--model', 'example'])
    monkeypatch.setattr(module.subprocess, 'Popen', lambda *args, **kwargs: pytest.fail('Unexpected model process'))
    with pytest.raises(SystemExit) as error:
        module.main()
    assert error.value.code == 2
