"""Test scan time and output limits only on a disposable hosted runner."""
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 4):
        raise SystemExit('Requires a disposable Windows runner and freshly built fixtures.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    host, plugin, fault_host = (Path(value).resolve(strict=True) for value in sys.argv[1:])
    if any(not path.is_relative_to(runner) for path in (host, plugin, fault_host)) or [p.name for p in (host, plugin, fault_host)] != [
            'newsrs_vst3_host.exe', 'newsrs_vst3_realtime_fixture.dll', 'newsrs_vst3_scan_fault_host.exe']:
        raise SystemExit('Unexpected fixture paths.')
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'backend'))
    from newsrs.windows_vst3_scan import scan_classes
    from newsrs.windows_yue_inputs import ExpectedInput
    from newsrs.vst3_process import Vst3Error
    def expected(path):
        with path.open('rb') as stream: digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        return ExpectedInput(path, path.stat().st_size, digest)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    results = []
    with tempfile.TemporaryDirectory(prefix='newsrs-scan-fault-', dir=runner) as temporary:
        root = Path(temporary)
        for kind in ('stall', 'overflow'):
            target = root/(kind+'.dll'); target.write_bytes(b'test')
            marker = Path(str(target)+'.ids'); outcome = []
            def run():
                try: scan_classes(expected(fault_host), expected(target), timeout=3)
                except Exception as error: outcome.append(error)
            worker = threading.Thread(target=run); worker.start()
            deadline = time.monotonic()+10
            pids = []
            while worker.is_alive() and time.monotonic() < deadline:
                try:
                    values = marker.read_text().split()
                    if len(values) == 2: pids = [int(value) for value in values]; break
                except (OSError, ValueError): pass
                time.sleep(.02)
            if len(pids) != 2: raise RuntimeError('Fault host did not start')
            handles = [kernel.OpenProcess(0x00100000, False, pid) for pid in pids]
            if len(handles) != 2 or not all(handles): raise RuntimeError('Cannot track test processes')
            try:
                worker.join(timeout=15)
                if worker.is_alive() or len(outcome) != 1 or not isinstance(outcome[0], Vst3Error):
                    raise RuntimeError('Invalid scan was not rejected within the deadline')
                if any(kernel.WaitForSingleObject(handle, 5000) != 0 for handle in handles):
                    raise RuntimeError('A tracked fault process survived')
                target.unlink()
                if not scan_classes(expected(host), expected(plugin)):
                    raise RuntimeError('A subsequent healthy scan failed')
                results.append(kind)
            finally:
                for handle in handles: kernel.CloseHandle(handle)
    print(json.dumps({'windows_scan_faults_rejected':results, 'tracked_processes_stopped':True,
                      'healthy_scan_after_failure':True}), flush=True)


if __name__ == '__main__': main()
