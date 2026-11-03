import subprocess
import sys
import importlib.util
from pathlib import Path


def test_windows_ui_probe_refuses_non_hosted_environment(tmp_path):
    script = Path(__file__).resolve().parents[2] / 'tools/probes/windows_ui_smoke.py'
    result = subprocess.run([sys.executable, str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode != 0
    assert 'disposable GitHub-hosted Windows runner' in result.stderr
    assert list(tmp_path.iterdir()) == []


def test_only_the_launched_process_tree_is_considered(monkeypatch):
    probes = Path(__file__).resolve().parents[2] / 'tools/probes'
    monkeypatch.syspath_prepend(str(probes))
    spec = importlib.util.spec_from_file_location('windows_ui_probe', probes / 'windows_ui_smoke.py')
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    assert probe.descendants(10, {10: 1, 11: 10, 12: 11, 20: 1, 21: 20}) == {10, 11, 12}
