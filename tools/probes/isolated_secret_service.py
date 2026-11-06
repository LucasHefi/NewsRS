#!/usr/bin/env python3
"""Opt-in Secret Service test with a private D-Bus session and throwaway HOME."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]


def child(root: Path, bundle: Path | None = None):
    if (not root.is_absolute() or root.parent != Path(tempfile.gettempdir()).resolve()
            or not root.name.startswith('newsrs-secret-service-') or root.is_symlink()
            or Path.home() != root / 'home' or not os.environ.get('DBUS_SESSION_BUS_ADDRESS', '').startswith('unix:')):
        raise RuntimeError('Expected an isolated test home and D-Bus session')
    sys.path.insert(0, str(ROOT / 'backend'))
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from newsrs.credential_store import CredentialStore, CredentialError
    daemon = subprocess.Popen(['/usr/bin/gnome-keyring-daemon', '--unlock', '--foreground', '--components=secrets'],
                              stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              start_new_session=True)
    try:
        daemon.stdin.write(b'newsrs-disposable-password\n'); daemon.stdin.close()
        store = CredentialStore.system()
        for _ in range(100):
            if daemon.poll() is not None:
                raise RuntimeError('Disposable Secret Service stopped during startup')
            try:
                if store.get('openai') is None:
                    break
            except CredentialError:
                time.sleep(.1)
        else:
            raise RuntimeError('Disposable Secret Service did not become ready')
        owner = subprocess.run(['/usr/bin/gdbus', 'call', '--session', '--dest', 'org.freedesktop.DBus',
                                '--object-path', '/org/freedesktop/DBus', '--method',
                                'org.freedesktop.DBus.GetConnectionUnixProcessID', 'org.freedesktop.secrets'],
                               capture_output=True, text=True, check=True, timeout=5).stdout
        match = re.fullmatch(r'\(uint32 (\d+),\)\s*', owner)
        if not match or int(match.group(1)) != daemon.pid:
            raise RuntimeError('Secret Service is not the disposable daemon')
        client = TestClient(app)
        secret = 'newsrs-synthetic-key-only'
        try:
            saved = client.put('/api/v1/provider-credentials/openai', json={'key':secret})
            if saved.status_code != 200 or saved.json() != {'saved':True}: raise RuntimeError('Secret save failed')
            check = client.post('/api/v1/provider-credentials/openai/check')
            other = client.post('/api/v1/provider-credentials/anthropic/check')
            if check.json() != {'present':True} or other.json() != {'present':False}: raise RuntimeError('Provider isolation failed')
            if secret in saved.text + check.text + other.text: raise RuntimeError('Synthetic secret was returned by API')
            removed = client.delete('/api/v1/provider-credentials/openai')
            after = client.post('/api/v1/provider-credentials/openai/check')
            if removed.json() != {'removed':True} or after.json() != {'present':False}: raise RuntimeError('Secret removal failed')
        finally:
            client.close()
        browser = subprocess.run(['/usr/bin/node', str(ROOT/'tools/probes/provider_real_keyring_browser.cjs'),
                                  '--run-disposable-secret-service'], capture_output=True, text=True, timeout=60)
        if browser.returncode or json.loads(browser.stdout).get('ok') is not True:
            raise RuntimeError('Disposable browser test failed: ' + browser.stderr[-1000:])
        flatpak = None
        if bundle is not None:
            env = os.environ.copy()
            env['FLATPAK_USER_DIR'] = str(root/'installation')
            subprocess.run(['/usr/bin/flatpak','install','--user','--bundle','--noninteractive','--no-related',
                            '--no-deps','--assumeyes',str(bundle)], env=env, capture_output=True, check=True, timeout=90)
            permissions = subprocess.run(['/usr/bin/flatpak','info','--user','--show-permissions',
                                          'io.github.LucasHefi.NewsRS','prototype'], env=env,
                                         capture_output=True, text=True, check=True, timeout=10).stdout
            code = '''import json
from fastapi.testclient import TestClient
from newsrs.main import app
c=TestClient(app)
r=c.put('/api/v1/provider-credentials/openai',json={'key':'newsrs-flatpak-synthetic-key'})
if r.status_code==200:
 check=c.post('/api/v1/provider-credentials/openai/check')
 delete=c.delete('/api/v1/provider-credentials/openai')
 after=c.post('/api/v1/provider-credentials/openai/check')
 print(json.dumps({'save':r.status_code,'present':check.json().get('present'),'removed':delete.json().get('removed'),'after':after.json().get('present')}))
else:print(json.dumps({'save':r.status_code}))
c.close()'''
            execution = subprocess.run(['/usr/bin/flatpak','run','--user','--branch=prototype','--unshare=network',
                '--nodevice=all','--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3',
                'io.github.LucasHefi.NewsRS','-c',code], env=env, capture_output=True, text=True, timeout=60, check=True)
            flatpak = json.loads(execution.stdout)
            flatpak['secret_service_talk_permission'] = bool(re.search(r'^org\.freedesktop\.secrets=talk\s*$', permissions, re.MULTILINE))
        print(json.dumps({'ok':True,'private_dbus_session':True,'private_temporary_home':True,
            'real_secret_service':True,'service_owner_matches_test_daemon':True,'synthetic_key_only':True,'save_check_remove':True,
            'real_browser_save_check_remove':True,'other_provider_isolated':True,'api_did_not_return_key':True,'network_provider_used':False,
            'flatpak':flatpak}))
    finally:
        if daemon.poll() is None:
            os.killpg(daemon.pid, signal.SIGTERM)
        try: daemon.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(daemon.pid, signal.SIGKILL); daemon.wait(timeout=5)
        daemon.stderr.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-test', action='store_true')
    parser.add_argument('--child', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--bundle-sha256')
    args = parser.parse_args()
    if args.child:
        child(args.child, args.bundle)
    elif args.run_isolated_test:
        bundle = None
        if args.bundle is not None:
            bundle = args.bundle.resolve(strict=True)
            if not args.bundle_sha256 or hashlib.sha256(bundle.read_bytes()).hexdigest() != args.bundle_sha256:
                parser.error('Bundle hash does not match')
        with tempfile.TemporaryDirectory(prefix='newsrs-secret-service-') as directory:
            root = Path(directory).resolve()
            for name in ('home', 'config', 'data', 'cache', 'runtime', 'installation'):
                (root / name).mkdir(mode=0o700)
            env = {'HOME':str(root/'home'), 'XDG_CONFIG_HOME':str(root/'config'), 'XDG_DATA_HOME':str(root/'data'),
                   'XDG_CACHE_HOME':str(root/'cache'), 'XDG_RUNTIME_DIR':str(root/'runtime'),
                   'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8', 'PYTHONPATH':str(ROOT/'backend'),
                   'NODE_PATH':'/home/jolanda/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules'}
            command = ['/usr/bin/dbus-run-session', '--', sys.executable, str(Path(__file__).resolve()), '--child', str(root)]
            if bundle is not None: command += ['--bundle', str(bundle)]
            result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=180)
            if result.returncode:
                raise RuntimeError('Disposable Secret Service test failed: ' + result.stderr[-1000:])
            print(result.stdout.strip())
    else:
        parser.error('Explicit --run-isolated-test required')


if __name__ == '__main__':
    main()
