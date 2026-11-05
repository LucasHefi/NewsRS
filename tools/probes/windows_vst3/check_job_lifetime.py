"""Verify owned VST3 host cleanup after test supervisor termination on Windows."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from newsrs.windows_process_job import WindowsProcessJob
from check import classes, invoke

WRAPPER = r'''
import json, struct, subprocess, sys, time
if sys.stdin.readline() != 'start\n': raise SystemExit(2)
host, plugin, identifier, marker = sys.argv[1:]
p = subprocess.Popen([host, plugin, '--realtime=' + identifier], stdin=subprocess.PIPE,
                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
def read_exact(size):
 data = bytearray()
 while len(data) < size:
  part = p.stdout.read(size-len(data))
  if not part: raise RuntimeError('VST3 host exited early')
  data.extend(part)
 return bytes(data)
try:
 header=read_exact(12)
 if header[:8] != b'NRSV3\x04\x00\x00' or struct.unpack('<I',header[8:])[0] != 513:
  raise RuntimeError('Unexpected VST3 host header')
 p.stdin.write(struct.pack('<I',512) + struct.pack('<1024f', *([0.25, -0.25]*512)))
 p.stdin.flush()
 if read_exact(4) != struct.pack('<I',512) or read_exact(4096) != b'\0'*4096:
  raise RuntimeError('Unexpected synthetic delayed block')
 with open(marker + '.new','w',encoding='utf-8') as f: json.dump({'host':p.pid},f)
 import os
 os.replace(marker+'.new',marker)
 time.sleep(120)
finally:
 if p.poll() is None: p.terminate();p.wait(timeout=5)
'''


def owner(host, plugin, root, identifier):
    child = None
    with WindowsProcessJob() as job:
        try:
            child = subprocess.Popen([sys.executable, '-I', '-u', '-c', WRAPPER,
                                      str(host), str(plugin), identifier, str(root / 'ready.json')],
                                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            # The cooperative wrapper has not started the plugin yet.
            job.assign(child)
            child.stdin.write(b'start\n'); child.stdin.flush()
            (root / 'wrapper.pid').write_text(str(child.pid), encoding='ascii')
            while child.poll() is None:
                time.sleep(.1)
            raise RuntimeError('VST3 wrapper stopped: ' + child.stderr.read().decode('utf-8', errors='replace')[-2000:])
        finally:
            if child is not None and child.poll() is None:
                child.terminate(); child.wait(timeout=5)


def main():
    if sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise SystemExit('Use only a disposable GitHub-hosted Windows runner.')
    if len(sys.argv) not in (3, 6):
        raise SystemExit('Expected built host and synthetic fixture.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    host, plugin = (Path(value).resolve(strict=True) for value in sys.argv[1:3])
    if (not host.is_relative_to(runner) or not plugin.is_relative_to(runner)
            or host.name != 'newsrs_vst3_host.exe' or plugin.name != 'newsrs_vst3_realtime_fixture.dll'):
        raise SystemExit('Only freshly built test binaries below RUNNER_TEMP are allowed.')
    if len(sys.argv) == 6:
        if sys.argv[3] != '--owner': raise SystemExit('Invalid mode')
        root = Path(sys.argv[4]).resolve(strict=True)
        if root.parent != runner or not root.name.startswith('newsrs-vst3-job-'):
            raise SystemExit('Invalid temporary directory')
        owner(host, plugin, root, sys.argv[5]); return
    listing = invoke(host, plugin, '--list')
    if listing.returncode: raise RuntimeError('Synthetic fixture listing failed')
    identifier = classes(listing.stdout)['Synthetic fixed delay']
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]; kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]; kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]; kernel.CloseHandle.restype = wintypes.BOOL
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-job-', dir=runner) as temporary:
        root = Path(temporary); supervisor = control = None; handles = []
        try:
            control = subprocess.Popen([sys.executable, '-I', '-c', 'import time;time.sleep(120)'],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            supervisor = subprocess.Popen([sys.executable, '-I', str(Path(__file__).resolve()), str(host), str(plugin),
                                           '--owner', str(root), identifier], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and supervisor.poll() is None and not (root / 'ready.json').exists():
                time.sleep(.05)
            if not (root / 'ready.json').is_file() or not (root / 'wrapper.pid').is_file():
                detail = supervisor.stderr.read().decode('utf-8', errors='replace')[-2000:] if supervisor.poll() is not None else 'timed out'
                raise RuntimeError('Owned VST3 process did not reach processing: ' + detail)
            pids = [int((root / 'wrapper.pid').read_text(encoding='ascii')),
                    json.loads((root / 'ready.json').read_text(encoding='utf-8'))['host']]
            for pid in pids:
                handle = kernel.OpenProcess(0x100000, False, pid)
                if not handle: raise ctypes.WinError(ctypes.get_last_error())
                handles.append(handle)
                if kernel.WaitForSingleObject(handle, 0) != 258: raise RuntimeError('Owned process exited early')
            supervisor.terminate(); supervisor.wait(timeout=10)
            if any(kernel.WaitForSingleObject(handle, 10000) != 0 for handle in handles):
                raise RuntimeError('Owned VST3 process survived supervisor termination')
            if control.poll() is not None: raise RuntimeError('Unrelated control process was affected')
            fresh = invoke(host, plugin, '--realtime=' + identifier, struct.pack('<I', 0))
            if fresh.returncode or fresh.stdout[:8] != b'NRSV3\x04\x00\x00':
                raise RuntimeError('Fresh host failed after supervisor termination')
            print(json.dumps({'ok': True, 'host_processed_before_owner_killed': True,
                'wrapper_and_host_exited': True, 'unrelated_process_unaffected': True,
                'fresh_host_started': True}), flush=True)
        finally:
            for handle in handles: kernel.CloseHandle(handle)
            for process in (supervisor, control):
                if process is not None and process.poll() is None:
                    process.terminate(); process.wait(timeout=10)


if __name__ == '__main__': main()
