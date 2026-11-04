import importlib.util
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest


@pytest.fixture
def probe(monkeypatch):
    directory = Path(__file__).resolve().parents[2] / 'tools/probes'
    monkeypatch.syspath_prepend(str(directory))
    spec = importlib.util.spec_from_file_location('flatpak_bundle_gpu_test', directory/'flatpak_bundle_gpu.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gpu_memory_reports_only_requested_pid(probe, monkeypatch):
    output = '# gpu pid type fb ccpm command\n0 42 G 250 0 other\n0 123 C+G 3072 0 own\n1 123 C+G 20 0 own\n'
    monkeypatch.setattr(probe.subprocess, 'run', lambda *a, **kw: SimpleNamespace(stdout=output))
    assert probe.owned_gpu_memory_reported_mb(123) == 3072
    assert probe.owned_gpu_memory_reported_mb(999) is None


def test_gpu_memory_query_failure_is_not_fabricated(probe, monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired('nvidia-smi', 5)
    monkeypatch.setattr(probe.subprocess, 'run', timeout)
    assert probe.owned_gpu_memory_reported_mb(123) is None


def test_variant_download_requires_explicit_opt_in(probe, monkeypatch):
    monkeypatch.setattr(probe.subprocess, 'run', lambda *a, **kw: pytest.fail('must not start a process'))
    monkeypatch.setattr(probe.signal, 'signal', lambda *a: None)
    monkeypatch.setattr('sys.argv', ['probe', '--bundle', 'unused', '--bundle-sha256', '0'*64,
                                    '--deb', 'unused', '--deb-sha256', '0'*64, '--run-synthetic-gpu',
                                    '--model', 'yue2-3b-q5_k_m'])
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2


@pytest.mark.parametrize('flags', [
    ['--cancel-during-generation'],
    ['--cancel-during-generation', '--long-run', '--reject-source-during-generation'],
    ['--cancel-during-generation', '--long-run', '--kill-companion-during-generation'],
    ['--cancel-during-generation', '--long-run', '--verify-gpu-telemetry'],
])
def test_cancellation_probe_rejects_conflicting_modes_before_process(probe, monkeypatch, flags):
    monkeypatch.setattr(probe.subprocess, 'run', lambda *a, **kw: pytest.fail('must not start a process'))
    monkeypatch.setattr(probe.signal, 'signal', lambda *a: None)
    monkeypatch.setattr('sys.argv', ['probe', '--bundle', 'unused', '--bundle-sha256', '0'*64,
                                    '--deb', 'unused', '--deb-sha256', '0'*64, '--run-synthetic-gpu', *flags])
    with pytest.raises(SystemExit) as error:
        probe.main()
    assert error.value.code == 2
