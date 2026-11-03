#!/usr/bin/env python3
"""Probe worker prerequisites in an existing Flatpak runtime, without OBS.

The probe starts only Python and a disposable nested bubblewrap running true.
It does not start the NewsRS worker, a model, OBS, audio or network access.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


INNER = r'''
import ctypes, importlib, json, os, shutil, subprocess, sys

result = {'python': sys.version.split()[0], 'runtime_bwrap': bool(shutil.which('bwrap')),
          'runtime_nvidia_smi': bool(shutil.which('nvidia-smi'))}
try:
    importlib.import_module('newsrs.music_daemon')
    result['worker_import'] = 'ok'
except Exception as error:
    result['worker_import'] = type(error).__name__

try:
    from newsrs.music_supervisor import _gpu_free_mib
    result['worker_gpu_free_mib'] = _gpu_free_mib()
except Exception as error:
    result['worker_gpu_free_error'] = type(error).__name__

class Memory(ctypes.Structure):
    _fields_ = [('total', ctypes.c_ulonglong), ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]
try:
    nvml = ctypes.CDLL('libnvidia-ml.so.1')
    status = nvml.nvmlInit_v2()
    if status:
        result['nvml'] = f'init_error_{status}'
    else:
        try:
            device = ctypes.c_void_p()
            status = nvml.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(device))
            memory = Memory()
            if not status:
                status = nvml.nvmlDeviceGetMemoryInfo(device, ctypes.byref(memory))
            if status:
                result['nvml'] = f'device_error_{status}'
            else:
                result['nvml'] = 'ok'
                result['nvml_free_mib'] = memory.free // (1024 * 1024)
        finally:
            nvml.nvmlShutdown()
except OSError:
    result['nvml'] = 'library_unavailable'

try:
    child = subprocess.run([sys.argv[1], '--unshare-all', '--die-with-parent', '--ro-bind', '/usr', '/usr',
                            '--ro-bind', '/lib', '/lib', '--ro-bind', '/lib64', '/lib64',
                            '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache',
                            '--proc', '/proc', '--dev', '/dev', '/usr/bin/true'],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    result['nested_bwrap_exit'] = child.returncode
    result['nested_bwrap_error'] = child.stderr.strip()[:300]
except (OSError, subprocess.TimeoutExpired) as error:
    result['nested_bwrap_error'] = type(error).__name__
print(json.dumps(result, sort_keys=True))
'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', help='Explicitně spustit testovací Python ve Flatpaku.')
    args = parser.parse_args()
    if not args.run:
        parser.error('Použijte --run pro spuštění testu.')
    workspace = Path(__file__).resolve().parents[2]
    backend = workspace / 'backend'
    site = workspace / '.venv' / 'lib' / f'python{sys.version_info.major}.{sys.version_info.minor}' / 'site-packages'
    bwrap = Path('/usr/bin/bwrap')
    if not backend.is_dir() or not site.is_dir() or not bwrap.is_file():
        print('Chybí pracovní prostředí nebo bubblewrap.', file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-worker-') as temporary:
        folder = Path(temporary)
        copied_bwrap = folder / 'bwrap'
        shutil.copy2(bwrap, copied_bwrap)
        host = subprocess.run([str(copied_bwrap), '--unshare-all', '--die-with-parent', '--ro-bind', '/usr', '/usr',
                               '--ro-bind', '/lib', '/lib', '--ro-bind', '/lib64', '/lib64',
                               '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache',
                               '--proc', '/proc', '--dev', '/dev', '/usr/bin/true'],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        command = ['flatpak', 'run', '--sandbox', '--no-session-bus', '--unshare=network', '--nodevice=all',
                   '--device=dri', f'--filesystem={backend}:ro', f'--filesystem={site}:ro',
                   f'--filesystem={folder}:ro', '--env=PYTHONDONTWRITEBYTECODE=1',
                   f'--env=PYTHONPATH={backend}:{site}', '--command=python3', 'com.obsproject.Studio',
                   '-c', INNER, str(copied_bwrap)]
        process = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        if process.returncode:
            print('Flatpak probe failed.', file=sys.stderr)
            return 1
        data = json.loads(process.stdout)
        data['host_bwrap_exit'] = host.returncode
        data['host_bwrap_error'] = host.stderr.strip()[:300]
        print(json.dumps(data, ensure_ascii=False, sort_keys=True))
        return 0


if __name__ == '__main__':
    sys.exit(main())
