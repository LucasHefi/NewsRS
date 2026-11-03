#!/usr/bin/env python3
"""Opt-in packaged Flatpak OBS status check through a test-only local relay."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import select
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / 'tools/probes/obs_runtime_isolation.py'
APP_ID = 'io.github.LucasHefi.NewsRS'
CLIENT = r'''
import json, sys
from fastapi.testclient import TestClient
from newsrs.main import app
settings=json.loads(sys.stdin.readline())
client=TestClient(app,client=('127.0.0.1',1234))
response=client.post('/api/v1/obs/check',json=settings)
wrong=client.post('/api/v1/obs/check',json={'port':settings['port'],'password':'intentionally-wrong-test-password'})
print(json.dumps({'status':response.status_code,'snapshot':response.json(),
                  'wrong_status':wrong.status_code,'wrong_code':wrong.headers.get('x-newsrs-obs-error')}))
'''


class Relay(socketserver.ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = True

    def __init__(self, unix_path):
        self.unix_path = unix_path
        super().__init__(('127.0.0.1',0), Handler)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as upstream:
            upstream.settimeout(5)
            upstream.connect(str(self.server.unix_path))
            upstream.settimeout(None)
            peers={self.request:upstream,upstream:self.request}
            while peers:
                readable,_,_=select.select(list(peers),[],[],10)
                if not readable:
                    break
                for source in readable:
                    data=source.recv(65536)
                    if not data:
                        return
                    peers[source].sendall(data)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-obs',action='store_true')
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--bundle-sha256',required=True)
    args=parser.parse_args()
    if not args.run_isolated_obs:
        parser.error('Explicit isolated OBS opt-in is required.')
    bundle=args.bundle.resolve(strict=True)
    if len(args.bundle_sha256)!=64 or hashlib.sha256(bundle.read_bytes()).hexdigest()!=args.bundle_sha256:
        raise ValueError('Unexpected Flatpak bundle hash.')
    control=subprocess.run([sys.executable,str(OBS),'--negative-control'],stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE,text=True,timeout=30,check=True)
    if json.loads(control.stdout).get('negative_control_pass') is not True:
        raise RuntimeError('Isolation negative control failed; OBS was not started.')
    with tempfile.TemporaryDirectory(prefix='newsrs-flatpak-obs-direct-') as temporary:
        root=Path(temporary)
        paths={name:root/name for name in ('home','data','config','cache','runtime','installation')}
        for path in paths.values():path.mkdir(mode=0o700)
        env={'HOME':str(paths['home']),'XDG_DATA_HOME':str(paths['data']),
             'XDG_CONFIG_HOME':str(paths['config']),'XDG_CACHE_HOME':str(paths['cache']),
             'XDG_RUNTIME_DIR':str(paths['runtime']),'FLATPAK_USER_DIR':str(paths['installation']),
             'DBUS_SESSION_BUS_ADDRESS':'unix:path=/nonexistent','PATH':'/usr/bin:/bin','LANG':'C.UTF-8'}
        subprocess.run(['flatpak','install','--user','--bundle','--noninteractive','--no-related',
                        '--no-deps','--assumeyes',str(bundle)],env=env,stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=90)
        location=subprocess.run(['flatpak','info','--user','--show-location',APP_ID,'prototype'],
                                env=env,stdout=subprocess.PIPE,text=True,check=True).stdout.strip()
        if not Path(location).resolve().is_relative_to(paths['installation'].resolve()):
            raise RuntimeError('Flatpak installation is not disposable.')
        obs=subprocess.Popen([sys.executable,str(OBS),'--obs-direct-bridge'],stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1,close_fds=True)
        try:
            if not select.select([obs.stdout],[],[],30)[0]:raise RuntimeError('OBS isolation probe did not start.')
            shared=Path(json.loads(obs.stdout.readline())['shared'])
            info=shared.lstat()
            if (shared.name!='shared' or not shared.parent.name.startswith('newsrs-obs-runtime-check-')
                    or shared.parent.parent!=Path(tempfile.gettempdir()) or not stat.S_ISDIR(info.st_mode)
                    or info.st_uid!=os.getuid() or info.st_mode & 0o077):
                raise RuntimeError('Unexpected shared test directory.')
            ready=shared/'ready.json'
            deadline=time.monotonic()+40
            while not ready.is_file():
                if obs.poll() is not None:raise RuntimeError('Isolated OBS exited before readiness.')
                if time.monotonic()>deadline:raise RuntimeError('Isolated relay did not become ready.')
                time.sleep(.05)
            info=ready.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink!=1:
                raise RuntimeError('Unsafe test configuration.')
            settings=json.loads(ready.read_text())
            ready.unlink()
            password=settings['password']
            if not isinstance(password,str) or not password:raise RuntimeError('Invalid test password.')
            unix=shared/'obs-relay.sock'
            info=unix.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077:
                raise RuntimeError('Unsafe isolated relay socket.')
            with Relay(unix) as relay:
                thread=threading.Thread(target=relay.serve_forever,daemon=True)
                thread.start()
                try:
                    port=relay.server_address[1]
                    command=['flatpak','run','--user','--branch=prototype','--sandbox','--no-session-bus',
                             '--share=network','--nosocket=x11','--nosocket=wayland','--nosocket=pulseaudio',
                             '--nodevice=all','--env=PYTHONPATH=/app/lib/newsrs/python',
                             '--command=python3',APP_ID,'-c',CLIENT]
                    client=subprocess.run(command,env=env,input=json.dumps({'port':port,'password':password})+'\n',
                                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=35,check=True)
                    if password in client.stdout or password in client.stderr:
                        raise RuntimeError('Test credential leaked into output.')
                    result=json.loads(client.stdout)
                    snapshot=result['snapshot']
                    ok=(result['status']==200 and snapshot['active'] is False and snapshot['port']==port
                        and snapshot['obs_version']=='33.0.1' and result['wrong_status']==502
                        and result['wrong_code']=='authentication')
                finally:
                    relay.shutdown()
                    thread.join(timeout=5)
            (shared/'done.json').write_text(json.dumps({'ok':ok}))
            stdout,stderr=obs.communicate(timeout=25)
            if obs.returncode or not ok:raise RuntimeError('Flatpak OBS direct snapshot failed.')
            observation=json.loads(stdout)
            if (not observation['pass'] or not observation['obs_smoke']['direct_test']['client_finished']
                    or observation['obs_smoke']['relay_socket_removed'] is not True
                    or observation['obs_smoke']['obs_exit_code']!=0):
                raise RuntimeError('OBS isolation or cleanup did not pass.')
            print(json.dumps({'ok':True,'bundle_sha256':args.bundle_sha256,'negative_control_pass':True,
                              'client':result,'obs':observation},indent=2))
        finally:
            if obs.poll() is None:
                obs.send_signal(signal.SIGINT)
                try:obs.wait(timeout=10)
                except subprocess.TimeoutExpired:obs.kill();obs.wait(timeout=5)
            if obs.stdout:obs.stdout.close()
            if obs.stderr:obs.stderr.close()


if __name__=='__main__':
    sys.exit(main())
