#!/usr/bin/env python3
"""Opt-in packaged Flatpak snapshot against OBS in the guarded private runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / 'tools/probes/obs_runtime_isolation.py'
APP_ID = 'io.github.LucasHefi.NewsRS'
CLIENT = r'''
import json, os, socket
from pathlib import Path
from fastapi.testclient import TestClient
from newsrs.main import app
path=os.environ['NEWSRS_OBS_BROKER_SOCKET']
port=int(os.environ['NEWSRS_TEST_OBS_PORT'])
try:
    with socket.create_connection(('127.0.0.1',port),timeout=.5): direct=True
except OSError: direct=False
try:
    with open(str(Path(path).parent/'write-probe'),'x') as stream: stream.write('synthetic')
    writable=True
except OSError: writable=False
with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as sock:
    sock.settimeout(10);sock.connect(path);sock.sendall(b'{"operation":"StartStream"}\n')
    invalid=json.loads(sock.makefile('rb').readline())
response=TestClient(app,client=('127.0.0.1',1234)).post('/api/v1/obs/broker/check',json={})
print(json.dumps({'direct_tcp':direct,'directory_writable':writable,'invalid':invalid,
                  'status':response.status_code,'snapshot':response.json()}))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-obs', action='store_true')
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--bundle-sha256', required=True)
    args = parser.parse_args()
    if not args.run_isolated_obs:
        parser.error('Explicit isolated OBS opt-in is required.')
    bundle = args.bundle.resolve(strict=True)
    if (not re.fullmatch('[0-9a-f]{64}', args.bundle_sha256)
            or hashlib.sha256(bundle.read_bytes()).hexdigest() != args.bundle_sha256):
        raise ValueError('Unexpected Flatpak bundle hash.')
    control = subprocess.run([sys.executable, str(OBS), '--negative-control'], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, text=True, timeout=30, check=True)
    if json.loads(control.stdout).get('negative_control_pass') is not True:
        raise RuntimeError('Isolation negative control failed; OBS was not started.')

    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-obs-client-') as temporary:
        root = Path(temporary)
        paths = {name: root / name for name in ('home', 'data', 'config', 'cache', 'runtime', 'installation')}
        for path in paths.values():
            path.mkdir(mode=0o700)
        env = {'HOME':str(paths['home']), 'XDG_DATA_HOME':str(paths['data']),
               'XDG_CONFIG_HOME':str(paths['config']), 'XDG_CACHE_HOME':str(paths['cache']),
               'XDG_RUNTIME_DIR':str(paths['runtime']), 'FLATPAK_USER_DIR':str(paths['installation']),
               'DBUS_SESSION_BUS_ADDRESS':'unix:path=/nonexistent', 'PATH':'/usr/bin:/bin', 'LANG':'C.UTF-8'}
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related',
                        '--no-deps','--assumeyes',str(bundle)], env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=90)
        location=subprocess.run(['flatpak','info','--user','--show-location',APP_ID,'prototype'],
                                env=env,stdout=subprocess.PIPE,text=True,check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(paths['installation'].resolve()):
            raise RuntimeError('Flatpak installation is not disposable.')
        obs = subprocess.Popen([sys.executable,str(OBS),'--obs-broker'],stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1,close_fds=True)
        try:
            if not select.select([obs.stdout],[],[],30)[0]:
                raise RuntimeError('OBS isolation probe did not start.')
            shared=Path(json.loads(obs.stdout.readline())['shared'])
            info=shared.lstat()
            if (shared.name!='shared' or not shared.parent.name.startswith('newsrs-obs-runtime-check-')
                    or shared.parent.parent != Path(tempfile.gettempdir()) or not stat.S_ISDIR(info.st_mode)
                    or info.st_uid != os.getuid() or info.st_mode & 0o077):
                raise RuntimeError('Unexpected shared test directory.')
            deadline=time.monotonic()+40
            ready=shared/'ready.json'
            while not ready.is_file():
                if obs.poll() is not None:
                    raise RuntimeError('Isolated OBS or its broker exited before readiness.')
                if time.monotonic()>deadline:
                    raise RuntimeError('Isolated broker did not become ready.')
                time.sleep(.05)
            details=json.loads(ready.read_text())
            directory=details['directory']
            if not re.fullmatch(r'newsrs-obs-[a-z0-9_]+',directory):
                raise RuntimeError('Unexpected broker directory.')
            socket_path=shared/directory/'status.sock'
            info=socket_path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
                raise RuntimeError('Unsafe broker socket.')
            command=['flatpak','run','--user','--branch=prototype','--sandbox','--no-session-bus',
                     '--unshare=network','--nosocket=x11','--nosocket=wayland','--nosocket=pulseaudio',
                     '--nodevice=all',f'--filesystem={shared}:ro',
                     f'--env=NEWSRS_OBS_BROKER_SOCKET={socket_path}',
                     f"--env=NEWSRS_TEST_OBS_PORT={int(details['port'])}",
                     '--env=PYTHONPATH=/app/lib/newsrs/python','--command=python3',APP_ID,'-c',CLIENT]
            client=subprocess.run(command,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,text=True,timeout=35,check=True)
            result=json.loads(client.stdout)
            snapshot=result['snapshot']
            ok=(result['status']==200 and result['direct_tcp'] is False and result['directory_writable'] is False
                and result['invalid']=={'ok':False,'error':'invalid_request'}
                and snapshot['active'] is False and snapshot['port']==details['port']
                and snapshot['obs_version']=='33.0.1')
            (shared/'done.json').write_text(json.dumps({'ok':ok}))
            stdout,stderr=obs.communicate(timeout=25)
            if obs.returncode or not ok:
                raise RuntimeError('Flatpak OBS snapshot failed.')
            observation=json.loads(stdout)
            if (not observation['pass'] or not observation['obs_smoke']['broker_test']['client_finished']
                    or observation['obs_smoke']['broker_socket_removed'] is not True
                    or observation['obs_smoke']['obs_exit_code'] != 0):
                raise RuntimeError('OBS isolation or broker did not pass.')
            print(json.dumps({'ok':True,'bundle_sha256':args.bundle_sha256,'negative_control_pass':True,
                              'client':result,'obs':observation},indent=2))
        finally:
            if obs.poll() is None:
                obs.send_signal(signal.SIGINT)
                try:obs.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    obs.kill();obs.wait(timeout=5)
            if obs.stdout:obs.stdout.close()
            if obs.stderr:obs.stderr.close()


if __name__ == '__main__':
    sys.exit(main())
