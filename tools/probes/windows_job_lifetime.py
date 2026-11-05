#!/usr/bin/env python3
"""Test job cleanup using only owned processes on a disposable Windows runner."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))
from newsrs.windows_process_job import WindowsProcessJob

CHILD = r'''
import json,subprocess,sys,time
if sys.stdin.readline()!='start\n': raise SystemExit(2)
child=subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(120)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
print(json.dumps({'grandchild':child.pid}),flush=True)
time.sleep(120)
'''


def owner(directory):
    child=None
    with WindowsProcessJob() as job:
        try:
            child=subprocess.Popen([sys.executable,'-I','-u','-c',CHILD],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL,text=True)
            job.assign(child)
            child.stdin.write('start\n');child.stdin.flush()
            info=json.loads(child.stdout.readline())
            (directory/'pids.json').write_text(json.dumps({'child':child.pid,**info}),encoding='utf-8')
            time.sleep(120)
        finally:
            if child and child.poll() is None:
                child.terminate();child.wait(timeout=5)


def main():
    if sys.platform!='win32' or os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('RUNNER_ENVIRONMENT')!='github-hosted':
        raise SystemExit('Use only a disposable GitHub-hosted Windows runner.')
    runner=Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    if len(sys.argv)==3 and sys.argv[1]=='--owner':
        directory=Path(sys.argv[2]).resolve(strict=True)
        if directory.parent!=runner or not directory.name.startswith('newsrs-job-test-'):raise SystemExit('Invalid test directory')
        owner(directory);return
    if len(sys.argv)!=1:raise SystemExit('Invalid arguments')
    kernel=ctypes.WinDLL('kernel32',use_last_error=True,winmode=0x00000800)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];kernel.WaitForSingleObject.restype=wintypes.DWORD
    kernel.CloseHandle.argtypes=[wintypes.HANDLE];kernel.CloseHandle.restype=wintypes.BOOL
    with tempfile.TemporaryDirectory(prefix='newsrs-job-test-',dir=runner) as directory:
        root=Path(directory); parent=control=None;handles=[]
        try:
            control=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(120)'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            parent=subprocess.Popen([sys.executable,'-I',str(Path(__file__).resolve()),'--owner',str(root)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            deadline=time.monotonic()+20; marker=root/'pids.json'
            while time.monotonic()<deadline and parent.poll() is None and not marker.exists():time.sleep(.05)
            if not marker.exists():raise RuntimeError('Owned process tree did not start')
            pids=json.loads(marker.read_text(encoding='utf-8'))
            for pid in (pids['child'],pids['grandchild']):
                handle=kernel.OpenProcess(0x00100000,False,pid)  # SYNCHRONIZE
                if not handle:raise ctypes.WinError(ctypes.get_last_error())
                handles.append(handle)
                if kernel.WaitForSingleObject(handle,0)!=258:raise RuntimeError('Owned process was not running')
            parent.terminate();parent.wait(timeout=10)
            if any(kernel.WaitForSingleObject(handle,10000)!=0 for handle in handles):
                raise RuntimeError('Owned process survived job owner termination')
            if control.poll() is not None:raise RuntimeError('Unrelated control process was affected')
            print(json.dumps({'ok':True,'owner_terminated':True,'child_and_grandchild_exited':True,'unrelated_process_unaffected':True}))
        finally:
            for handle in handles:kernel.CloseHandle(handle)
            for process in (parent,control):
                if process and process.poll() is None:process.terminate();process.wait(timeout=10)


if __name__=='__main__':main()
