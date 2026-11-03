import subprocess
import sys
from pathlib import Path


def test_windows_ui_probe_refuses_non_hosted_environment(tmp_path):
    script = Path(__file__).resolve().parents[2] / 'tools/probes/windows_ui_smoke.py'
    result = subprocess.run([sys.executable, str(script)], cwd=tmp_path, capture_output=True, text=True, timeout=5)
    assert result.returncode != 0
    assert 'disposable GitHub-hosted Windows runner' in result.stderr
    assert list(tmp_path.iterdir()) == []
