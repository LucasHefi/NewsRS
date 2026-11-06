#!/usr/bin/env python3
"""Opt-in test of actual local_ui startup and login; uses only synthetic data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[2]


def owns_listener(pid):
    """Refuse to aim the browser at somebody else's service on the fixed port."""
    try:
        inodes = set()
        for entry in Path(f'/proc/{pid}/fd').iterdir():
            try:
                target = os.readlink(entry)
                if target.startswith('socket:[') and target.endswith(']'):
                    inodes.add(target[8:-1])
            except OSError:
                continue
        for line in Path('/proc/net/tcp').read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) > 9 and fields[1] == '0100007F:494D' and fields[3] == '0A' and fields[9] in inodes:
                return True
    except OSError:
        pass
    return False


def setup_in_terminal(launcher, access, env):
    secret = b'synteticke-heslo-2026-xyz'
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(str(launcher), [str(launcher),'access-setup',str(access)], env)
    output = bytearray(); first = second = False; status = None
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if select.select([fd],[],[],.1)[0]:
                try: output.extend(os.read(fd,4096))
                except OSError: pass
                if not first and b'15 znak' in output:
                    os.write(fd,secret+b'\n'); first=True
                if not second and b'Zopakujte heslo:' in output:
                    os.write(fd,secret+b'\n'); second=True
            done, child_status = os.waitpid(pid,os.WNOHANG)
            if done:
                status = child_status
                break
        while select.select([fd],[],[],0)[0]:
            try: chunk=os.read(fd,4096)
            except OSError: break
            if not chunk: break
            output.extend(chunk)
        if status is None or os.waitstatus_to_exitcode(status) != 0 or not first or not second or secret in output:
            raise RuntimeError('Packaged access setup failed or echoed the synthetic password.')
    finally:
        os.close(fd)
        if status is None:
            os.kill(pid,9); os.waitpid(pid,0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-local', action='store_true')
    parser.add_argument('--chromium', required=True)
    parser.add_argument('--package', type=Path)
    parser.add_argument('--expected-sha256')
    parser.add_argument('--sessions-only', action='store_true', help='Exercise active-session management instead of the general login scenario.')
    parser.add_argument('--short-idle', action='store_true', help='Run a disposable four-second session-expiration test.')
    args = parser.parse_args()
    if not args.run_synthetic_local or not Path(args.chromium).is_absolute() or not Path(args.chromium).is_file():
        parser.error('Explicit synthetic run and absolute Chromium path required.')
    if (args.package is None) != (args.expected_sha256 is None):
        parser.error('Package and expected SHA-256 must be supplied together.')
    if args.short_idle and (args.package or args.sessions_only):
        parser.error('Short idle requires the source version and its dedicated browser scenario.')
    with tempfile.TemporaryDirectory(prefix='newsrs-login-probe-') as directory:
        root = Path(directory)
        backend = ROOT/'backend'; web = ROOT/'frontend/dist'; launcher = None
        if args.package is not None:
            package = args.package.resolve(strict=True)
            digest = hashlib.sha256(package.read_bytes()).hexdigest()
            if digest != args.expected_sha256:
                raise RuntimeError('Package SHA-256 mismatch.')
            extracted = root / 'extracted'
            subprocess.run(['dpkg-deb','-x',str(package),str(extracted)],check=True,timeout=60)
            backend = extracted/'usr/lib/newsrs-prototype/python'
            web = extracted/'usr/share/newsrs-prototype/web'
            launcher = extracted/'usr/bin/newsrs-prototype'
            if not (backend/'newsrs/local_access.py').is_file() or not (web/'index.html').is_file() or not launcher.is_file():
                raise RuntimeError('Packaged login or web UI is missing.')
        sys.path.insert(0, str(backend))
        from newsrs.local_access import create_access_file
        data = root / 'data'; data.mkdir(mode=0o700)
        access = data / 'access.json'
        env = {**os.environ,'NEWSRS_DATA_DIR':str(data),'PYTHONPATH':str(backend)}
        if launcher:
            setup_in_terminal(launcher, access, env)
        else:
            create_access_file(access, 'synteticke-heslo-2026-xyz')
        python = str(ROOT/'.venv/bin/python')
        init = [str(launcher),'init'] if launcher else [python,'-m','newsrs.migrate']
        subprocess.run(init,env=env,stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=30)
        with tempfile.TemporaryFile(mode='w+t') as errors:
            command = ([python,str(ROOT/'tools/probes/local_access_short_idle_server.py'),'--web-dir',str(web),'--access-file',str(access)] if args.short_idle else
                       [str(launcher),'serve','--access-file',str(access)] if launcher else
                       [python,'-m','newsrs.local_ui','--web-dir',str(web),'--access-file',str(access)])
            service = subprocess.Popen(command,env=env,stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL,stderr=errors)
            try:
                opener = build_opener(ProxyHandler({}))
                for _ in range(100):
                    if service.poll() is not None:
                        raise RuntimeError('Test service exited before startup; the port may already be in use.')
                    try:
                        with opener.open('http://127.0.0.1:18765/api/v1/health',timeout=.2) as response:
                            if response.status == 200:
                                time.sleep(.2)
                                if service.poll() is None and owns_listener(service.pid):
                                    break
                    except OSError:
                        time.sleep(.05)
                else:
                    raise RuntimeError('Test service did not become ready.')
                script = 'session_idle_browser.cjs' if args.short_idle else 'session_management_browser.cjs' if args.sessions_only else 'ssh_access_browser.cjs'
                browser = subprocess.run(['node',str(ROOT/'tools/probes'/script),
                                          '--run-synthetic-auth','--chromium',args.chromium],
                                         capture_output=True,text=True,timeout=60)
                if browser.returncode:
                    print(browser.stderr[-3000:],file=sys.stderr)
                    raise RuntimeError('Synthetic browser check failed.')
                result = json.loads(browser.stdout)
                if result.get('ok') is not True or service.poll() is not None:
                    raise RuntimeError('Synthetic browser evidence is incomplete.')
                print(json.dumps({'ok':True,'actual_local_ui_entrypoint':True,'owned_listener_verified':True,'synthetic_data':True,
                                  'system_configuration_changed':False,'package_sha256':args.expected_sha256,
                                  'packaged_launcher_used': launcher is not None,
                                  'packaged_setup_hidden_input': launcher is not None,
                                  'browser':result},ensure_ascii=False))
            finally:
                if service.poll() is None:
                    service.terminate()
                    try: service.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        service.kill(); service.wait(timeout=5)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
