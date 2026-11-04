#!/usr/bin/env python3
"""Run disposable desktop recovery-selection browser tests inside a Flatpak."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
APP = 'io.github.LucasHefi.NewsRS'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--expected-selection-sha256', required=True)
    parser.add_argument('--expected-launcher-sha256', required=True)
    parser.add_argument('--expected-backup-api-sha256', required=True)
    parser.add_argument('--expected-ui-sha256', required=True)
    parser.add_argument('--host-deb', type=Path)
    parser.add_argument('--expected-host-sha256')
    parser.add_argument('--expected-running-sha256')
    parser.add_argument('--expected-worker-sha256')
    parser.add_argument('--chromium', type=Path, required=True)
    parser.add_argument('--run-disposable-browser', action='store_true')
    args = parser.parse_args()
    if not args.run_disposable_browser or not args.chromium.is_absolute() or not args.chromium.is_file():
        parser.error('Explicit disposable browser and an absolute Chromium binary are required.')
    bundle = args.bundle.resolve(strict=True)
    if not re.fullmatch('[a-f0-9]{64}', args.expected_sha256) or hashlib.sha256(bundle.read_bytes()).hexdigest() != args.expected_sha256:
        parser.error('Bundle hash does not match.')
    if any((args.host_deb, args.expected_host_sha256, args.expected_running_sha256, args.expected_worker_sha256)):
        if not all((args.host_deb, args.expected_host_sha256, args.expected_running_sha256, args.expected_worker_sha256)):
            parser.error('The host package and all three expected hashes are required together.')
        host_deb = args.host_deb.resolve(strict=True)
        if not re.fullmatch('[a-f0-9]{64}', args.expected_host_sha256) or hashlib.sha256(host_deb.read_bytes()).hexdigest() != args.expected_host_sha256:
            parser.error('Host package hash does not match.')
    else:
        host_deb = None
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-dataset-') as temporary:
        root = Path(temporary)
        for name in ('home', 'data', 'config', 'cache', 'runtime', 'installation'):
            (root / name).mkdir(mode=0o700)
        env = {'HOME': str(root/'home'), 'XDG_DATA_HOME': str(root/'data'), 'XDG_CONFIG_HOME': str(root/'config'),
               'XDG_CACHE_HOME': str(root/'cache'), 'XDG_RUNTIME_DIR': str(root/'runtime'),
               'FLATPAK_USER_DIR': str(root/'installation'), 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent',
               'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8', 'NODE_PATH': os.environ.get('NODE_PATH', '')}
        subprocess.run(['flatpak', 'install', '--user', '--bundle', '--noninteractive', '--no-related', '--no-deps', '--assumeyes', str(bundle)],
                       env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=90)
        location = Path(subprocess.run(['flatpak', 'info', '--user', '--show-location', APP, 'prototype'], env=env,
                                       capture_output=True, text=True, check=True, timeout=20).stdout.strip()).resolve(strict=True)
        if not location.is_relative_to((root/'installation').resolve()):
            raise RuntimeError('Flatpak installation is not disposable.')
        backend = location/'files/lib/newsrs/python'
        web = location/'files/share/newsrs/web'
        for name, expected in (('dataset_selection.py', args.expected_selection_sha256),
                               ('desktop_launcher.py', args.expected_launcher_sha256), ('backup_api.py', args.expected_backup_api_sha256)):
            if not re.fullmatch('[a-f0-9]{64}', expected) or hashlib.sha256((backend/'newsrs'/name).read_bytes()).hexdigest() != expected:
                raise RuntimeError('Packaged backend does not match.')
        if host_deb:
            host = root/'host'
            host.mkdir(mode=0o700)
            subprocess.run(['dpkg-deb', '--extract', str(host_deb), str(host)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=60)
            host_backend = host/'usr/lib/newsrs-prototype/python'
            for location, name, expected in ((backend, 'running_dataset.py', args.expected_running_sha256),
                                             (host_backend, 'running_dataset.py', args.expected_running_sha256),
                                             (host_backend, 'flatpak_worker_launcher.py', args.expected_worker_sha256)):
                if not re.fullmatch('[a-f0-9]{64}', expected) or hashlib.sha256((location/'newsrs'/name).read_bytes()).hexdigest() != expected:
                    raise RuntimeError('Packaged handoff component does not match.')
            env['NEWSRS_TEST_HOST_BACKEND_ROOT'] = str(host_backend)
            env['NEWSRS_TEST_HOST_LAUNCHER'] = str(host/'usr/bin/newsrs-prototype')
        assets = list((web/'assets').glob('index-*.js'))
        if len(assets) != 1 or not re.fullmatch('[a-f0-9]{64}', args.expected_ui_sha256) or hashlib.sha256(assets[0].read_bytes()).hexdigest() != args.expected_ui_sha256:
            raise RuntimeError('Packaged UI does not match.')
        env.update(NEWSRS_TEST_BACKEND_ROOT=str(backend), NEWSRS_TEST_WEB_ROOT=str(web), NEWSRS_TEST_FLATPAK='1')
        result = subprocess.run(['node', str(ROOT/'tools/probes/dataset_selection_browser.cjs'), '--run-disposable-browser',
                                 '--chromium', str(args.chromium)], env=env, capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise RuntimeError('Disposable browser failed: ' + result.stderr[-3000:])
        browser = json.loads(result.stdout)
        if not browser.get('ok') or not browser.get('packaged_flatpak'):
            raise RuntimeError('Disposable browser result is invalid.')
        print(json.dumps({'bundle_sha256': args.expected_sha256, 'disposable_installation': True, 'system_installation': False,
                          'host_deb_sha256': args.expected_host_sha256 if host_deb else None,
                          'synthetic_data_only': True, 'application_data_explicitly_mounted': True,
                          'host_network_shared_for_loopback': True, 'browser': browser}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
