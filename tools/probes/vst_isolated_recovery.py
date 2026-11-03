#!/usr/bin/env python3
"""Run one fixed VST probe inside a disposable device- and network-free Linux sandbox."""
import argparse
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys


PLUGINS = ('dpf-vst3-eq', 'lsp-vst2-compressor', 'lsp-vst3-compressor')


def checked_dependency_tree(root):
    # Reject host sockets/devices and links escaping the explicitly selected
    # dependency tree. This is not a defence against a racing same-user writer.
    if root.name != 'usr': raise ValueError('expected extracted usr directory')
    count = 0
    def fail(error): raise error
    for folder, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        for name in dirs + files:
            count += 1
            if count > 50000: raise ValueError('dependency tree too large')
            path = Path(folder) / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                if not path.resolve().is_relative_to(root): raise ValueError('link outside dependencies')
            elif not stat.S_ISREG(info.st_mode) and not stat.S_ISDIR(info.st_mode):
                raise ValueError('unsafe dependency file')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True, help='Already extracted Carla/JACK/plugin directory ending in usr')
    parser.add_argument('--plugin', choices=PLUGINS, required=True)
    args = parser.parse_args()
    if not sys.platform.startswith('linux'):
        parser.error('This probe requires Linux.')
    try:
        root = args.root.resolve(strict=True)
        if not root.is_dir(): raise OSError('not a directory')
        checked_dependency_tree(root)
        probe = Path(__file__).resolve(strict=True).with_name('vst3_dummy_recovery.py').resolve(strict=True)
    except (OSError, ValueError, RuntimeError):
        parser.error('The test files are unavailable.')
    # Only these fixed commands execute. No real device, network, home,
    # inherited environment, host X server, or writable host mount is shared.
    # The caller must choose a trusted, stable tree containing only test files.
    command = ['bwrap', '--die-with-parent', '--unshare-all', '--new-session', '--uid', '0', '--gid', '0',
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--ro-bind', '/lib', '/lib',
               '--ro-bind', '/lib64', '/lib64', '--ro-bind', '/etc', '/etc', '--ro-bind', str(root), '/work/deps',
               '--ro-bind', str(probe), '/work/probe.py', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp',
               '--perms', '1777', '--dir', '/tmp/.X11-unix', '--clearenv', '--setenv', 'PATH', '/usr/bin:/bin',
               '--setenv', 'HOME', '/tmp', '--setenv', 'LANG', 'C.UTF-8', '--setenv', 'NEWSRS_VST_ISOLATED', '1',
               '/usr/bin/python3', '/work/probe.py',
               '--root', '/work/deps', '--plugin', args.plugin, '--preconnected-dry', '--auto-dry']
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            return process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            try: os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            process.wait()
            print('VST test exceeded its time limit.', file=sys.stderr)
            return 1
    except OSError:
        print('Cannot start the isolated VST test.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
