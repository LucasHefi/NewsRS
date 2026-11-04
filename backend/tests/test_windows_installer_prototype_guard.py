"""Platform guards for the internal Windows packaging tools."""
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform == 'win32', reason='Exercises the non-Windows guard')
def test_builder_and_launcher_refuse_other_platforms_without_creating_stage(tmp_path):
    root=Path(__file__).resolve().parents[2]
    stage=tmp_path/'stage'
    built=subprocess.run([sys.executable,str(root/'tools/build_windows_prototype.py'),'--stage',str(stage)],capture_output=True,text=True,timeout=10)
    assert built.returncode!=0 and not stage.exists()
    launched=subprocess.run([sys.executable,str(root/'packaging/windows/launch.py')],capture_output=True,text=True,timeout=10)
    assert launched.returncode!=0 and not list(tmp_path.iterdir())
