"""Protect the disposable package upgrade probe from accidental execution."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


PROBE = Path(__file__).resolve().parents[2] / 'tools/probes/packaged_upgrade_smoke.py'


@pytest.mark.parametrize(('extra','expected'), [
    ([], 'Pass --run-synthetic-local'),
    (['--run-synthetic-local','--check-live-alert-history'], 'requires the 0049 to 0050 upgrade'),
    (['--run-synthetic-local','--live-alert-browser'], 'requires the upgrade check'),
])
def test_probe_rejects_invalid_options_before_launch(tmp_path, extra, expected):
    fake=tmp_path/'missing'
    result=subprocess.run([sys.executable,str(PROBE),'--old-deb',str(fake),'--old-sha256','0'*64,
        '--new-deb',str(fake),'--new-sha256','0'*64,'--flatpak',str(fake),'--flatpak-sha256','0'*64,*extra],
        cwd=tmp_path, env={**os.environ,'PATH':''}, capture_output=True,text=True,timeout=10)
    assert result.returncode==2 and expected in result.stderr
    assert list(tmp_path.iterdir())==[]
