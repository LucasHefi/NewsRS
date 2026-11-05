#!/usr/bin/env python3
"""Kill a disposable audio-bridge owner while its synthetic stream is active."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from windows_ui_smoke import process_tree


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Use only a disposable GitHub-hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    with tempfile.TemporaryDirectory(prefix='newsrs-audio-crash-', dir=runner) as directory:
        marker = Path(directory) / 'bridge-crash-ready.json'
        owner = subprocess.Popen([sys.executable, str(Path(__file__).with_name('windows_pipe_playlist.py')),
                                  '--crash-owner', str(marker)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        control = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(180)'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        handles = []
        try:
            deadline = time.monotonic() + 150
            while not marker.exists() and owner.poll() is None and time.monotonic() < deadline:
                time.sleep(.1)
            if not marker.exists(): raise RuntimeError('Owner did not start the synthetic stream')
            ids = json.loads(marker.read_text(encoding='utf-8'))
            if (set(ids) != {'bridge', 'encoder'} or any(type(value) is not int or value <= 0 for value in ids.values())
                    or ids['bridge'] == ids['encoder'] or not set(ids.values()).issubset(process_tree(owner.pid))):
                raise RuntimeError('Unexpected process tree')
            for pid in ids.values():
                handle = kernel.OpenProcess(0x00100000 | 0x1000, False, pid)
                if not handle: raise ctypes.WinError(ctypes.get_last_error())
                handles.append(handle)
                if kernel.WaitForSingleObject(handle, 0) != 258:
                    raise RuntimeError('Expected process was not running')
            owner.kill(); owner.wait(timeout=10)
            if any(kernel.WaitForSingleObject(handle, 10000) != 0 for handle in handles):
                raise RuntimeError('A bridge process survived its owner')
            if control.poll() is not None: raise RuntimeError('Unrelated process stopped')
            print(json.dumps({'active_synthetic_stream_before_owner_killed':True,
                              'bridge_and_encoder_stopped':True, 'unrelated_process_unaffected':True}), flush=True)
        finally:
            for handle in handles: kernel.CloseHandle(handle)
            for process in (owner, control):
                if process.poll() is None:
                    process.kill(); process.wait(timeout=10)


if __name__ == '__main__': main()
