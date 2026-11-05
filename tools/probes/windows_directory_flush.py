"""Probe directory flushing only inside an ephemeral GitHub-hosted runner."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import tempfile


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    root = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    kernel.FlushFileBuffers.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    with tempfile.TemporaryDirectory(prefix='newsrs-dir-flush-', dir=root) as directory:
        path = Path(directory)
        (path / 'synthetic.txt').write_bytes(b'test')
        results = []
        for label, access in [('read_attributes', 0x80), ('list_directory', 0x1 | 0x80),
                              ('generic_read', 0x80000000), ('generic_write', 0x40000000)]:
            handle = kernel.CreateFileW(str(path), access, 0x1 | 0x2, None, 3, 0x02000000 | 0x00200000, None)
            if handle == ctypes.c_void_p(-1).value:
                results.append({'access': label, 'opened': False, 'open_error': ctypes.get_last_error()})
                continue
            try:
                success = bool(kernel.FlushFileBuffers(handle))
                results.append({'access': label, 'opened': True, 'flushed': success,
                                'flush_error': None if success else ctypes.get_last_error()})
            finally:
                kernel.CloseHandle(handle)
        print(json.dumps({'ok': True, 'directory_flush_results': results,
                          'power_failure_tested': False}), flush=True)


if __name__ == '__main__':
    main()
