import os
from pathlib import Path
import subprocess
import sys

from newsrs.vst3_scan_lock import ScanLock


def test_lock_excludes_other_process_and_recovers(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));lock=ScanLock()
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    script="from newsrs.vst3_scan_lock import ScanLock; import sys; l=ScanLock(); ok=l.acquire(False); print('acquired' if ok else 'busy'); sys.exit(0)"
    assert lock.acquire(False)
    try:
        result=subprocess.run([sys.executable,'-c',script],cwd=backend,env=env,text=True,capture_output=True,check=True)
        assert result.stdout.strip()=='busy'
        assert not ScanLock().acquire(False)
    finally:lock.release()
    result=subprocess.run([sys.executable,'-c',script],cwd=backend,env=env,text=True,capture_output=True,check=True)
    assert result.stdout.strip()=='acquired'


def test_unsafe_lock_file_fails_closed(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));target=tmp_path/'elsewhere';target.write_text('untouched')
    (tmp_path/'.vst3-scan.lock').symlink_to(target)
    lock=ScanLock();assert not lock.acquire(False);assert not lock.acquire(False)
    assert target.read_text()=='untouched'
