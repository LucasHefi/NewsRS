#!/usr/bin/env python3
"""Opt-in isolated OpenSSH/Paramiko test; never contacts user SSH or VPN."""
import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from newsrs.ssh_tunnel import TunnelConfig, TunnelError, _healthy, open_tunnel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-ssh', action='store_true')
    parser.add_argument('--auth-browser', action='store_true')
    parser.add_argument('--sessions-only', action='store_true', help='Test individual browser-session revocation through SSH.')
    parser.add_argument('--chromium')
    args = parser.parse_args()
    if not args.run_isolated_ssh:
        parser.error('Pass --run-isolated-ssh to start a disposable loopback server.')
    if args.auth_browser and (not args.chromium or not Path(args.chromium).is_file()):
        parser.error('The auth browser scenario requires an explicit Chromium executable.')
    if args.sessions_only and not args.auth_browser:
        parser.error('The session scenario requires --auth-browser.')
    try:
        import paramiko
    except ImportError:
        parser.error('The optional test dependency Paramiko is unavailable.')

    with tempfile.TemporaryDirectory(prefix='newsrs-ssh-probe-') as directory:
        root = Path(directory)
        data = root / 'data'
        data.mkdir(mode=0o700)
        for name in ('host', 'wrong-host', 'client', 'wrong-client'):
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(root / name)], check=True)
        host_key = paramiko.Ed25519Key.from_private_key_file(str(root / 'host'))
        wrong_host = paramiko.Ed25519Key.from_private_key_file(str(root / 'wrong-host'))
        client_key = paramiko.Ed25519Key.from_private_key_file(str(root / 'client'))
        backend_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        backend_listener.bind(('127.0.0.1', 0)); backend_listener.listen(128)
        backend_port = backend_listener.getsockname()[1]
        if args.auth_browser:
            local_port = 18765
        else:
            with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as reserve:
                reserve.bind(('127.0.0.1', 0))
                local_port = reserve.getsockname()[1]
        ssh_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ssh_listener.bind(('127.0.0.1', 0)); ssh_listener.listen(16); ssh_listener.settimeout(.2)
        ssh_port = ssh_listener.getsockname()[1]
        known = root / 'known_hosts'
        known.write_text(f'[127.0.0.1]:{ssh_port} {host_key.get_name()} {host_key.get_base64()}\n')
        bad_known = root / 'bad_known_hosts'
        bad_known.write_text(f'[127.0.0.1]:{ssh_port} {wrong_host.get_name()} {wrong_host.get_base64()}\n')
        env = {**os.environ, 'NEWSRS_DATA_DIR': str(data), 'PYTHONPATH': str(ROOT / 'backend')}
        python = str(ROOT / '.venv/bin/python')
        access_path = data / 'access.json'
        if args.auth_browser:
            from newsrs.local_access import create_access_file
            create_access_file(access_path, 'synteticke-heslo-2026-xyz')
        subprocess.run([python, '-m', 'newsrs.migrate'], env=env, stdout=subprocess.DEVNULL, check=True)
        server_script = root / 'server.py'
        server_script.write_text('''import socket, sys, uvicorn\nfrom newsrs.main import app\nfrom newsrs.local_ui import mount_web\nfrom newsrs.db import default_database_path\nfrom pathlib import Path\napp.state.desktop_origin = 'http://127.0.0.1:' + sys.argv[2]\nif len(sys.argv)>4:\n from newsrs.local_access import AccessControl, load_access_file\n app.state.access_control = AccessControl(*load_access_file(Path(sys.argv[4])), database=default_database_path())\n app.state.access_origin = 'http://newsrs.localhost:18765'\nmount_web(app, Path(sys.argv[3]))\nsock = socket.socket(fileno=int(sys.argv[1]))\nuvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[sock])\n''')
        service = subprocess.Popen([python, str(server_script), str(backend_listener.fileno()), str(local_port),
                                    str(ROOT / 'frontend/dist'), *([str(access_path)] if args.auth_browser else [])], env=env, pass_fds=(backend_listener.fileno(),),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        backend_listener.close()
        stop = threading.Event()
        handlers = []
        destinations = []
        admitted = []

        class Server(paramiko.ServerInterface):
            def check_auth_publickey(self, username, key):
                okay = username == 'newsrs-test' and key == client_key
                admitted.append(okay)
                return paramiko.AUTH_SUCCESSFUL if okay else paramiko.AUTH_FAILED
            def get_allowed_auths(self, _username):
                return 'publickey'
            def check_channel_direct_tcpip_request(self, _channel, _origin, destination):
                destinations.append(destination)
                return (paramiko.OPEN_SUCCEEDED if destination == ('127.0.0.1', backend_port)
                        else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED)
            def check_channel_request(self, _kind, _channel):
                return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def bridge(channel):
            try:
                with closing(socket.create_connection(('127.0.0.1', backend_port), timeout=5)) as upstream:
                    upstream.settimeout(None)
                    while not stop.is_set():
                        readable, _, _ = select.select([channel, upstream], [], [], .2)
                        for source in readable:
                            chunk = source.recv(65536)
                            if not chunk:
                                return
                            (upstream if source is channel else channel).sendall(chunk)
            except (OSError, EOFError):
                pass
            finally:
                channel.close()

        def connection(sock):
            transport = paramiko.Transport(sock)
            transport.add_server_key(host_key)
            try:
                transport.start_server(server=Server())
                while transport.is_active() and not stop.is_set():
                    channel = transport.accept(timeout=.2)
                    if channel is not None:
                        worker = threading.Thread(target=bridge, args=(channel,), daemon=True)
                        handlers.append(worker); worker.start()
            except (OSError, EOFError, paramiko.SSHException):
                pass
            finally:
                transport.close()

        def listener():
            while not stop.is_set():
                try:
                    sock, _ = ssh_listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                worker = threading.Thread(target=connection, args=(sock,), daemon=True)
                handlers.append(worker); worker.start()

        listening = threading.Thread(target=listener, daemon=True)
        listening.start()
        opener = build_opener(ProxyHandler({}))
        config = TunnelConfig(host='127.0.0.1', user='newsrs-test', identity=root / 'client',
                              known_hosts=known, ssh_port=ssh_port, local_port=local_port, server_port=backend_port)
        try:
            # The pre-bound service cannot race another local listener.
            for _ in range(100):
                if service.poll() is not None: raise RuntimeError('Test service exited early')
                try:
                    with opener.open(f'http://127.0.0.1:{backend_port}/api/v1/health', timeout=.2) as response:
                        if response.status == 200: break
                except OSError:
                    time.sleep(.05)
            else:
                raise RuntimeError('Test service did not start')
            with open_tunnel(config, readiness_timeout=20):
                base = f'http://127.0.0.1:{local_port}'
                if args.auth_browser:
                    script = 'session_management_browser.cjs' if args.sessions_only else 'ssh_access_browser.cjs'
                    browser = subprocess.run(['node',str(ROOT / 'tools/probes' / script),
                                              '--run-synthetic-auth','--chromium',args.chromium],
                                             capture_output=True,text=True,timeout=60)
                    if browser.returncode:
                        print(browser.stderr[-3000:], file=sys.stderr)
                        raise RuntimeError('Synthetic browser authentication failed.')
                    browser_result=json.loads(browser.stdout)
                    assert browser_result.get('ok') is True
                else:
                    with opener.open(base + '/') as response:
                        assert response.status == 200 and b'<html' in response.read().lower()
                    payload = json.dumps({'title': 'Fiktivni zdroj', 'url': 'https://example.org/rss'}).encode()
                    request = Request(base + '/api/v1/feeds', data=payload, method='POST',
                                      headers={'Origin': base, 'Content-Type': 'application/json'})
                    with opener.open(request) as response:
                        assert response.status == 201
                    with opener.open(base + '/api/v1/feeds') as response:
                        assert len(json.load(response)) == 1
                    request = Request(base + '/api/v1/feeds', data=payload, method='POST',
                                      headers={'Origin': 'https://attacker.example', 'Content-Type': 'application/json'})
                    try:
                        opener.open(request)
                        raise AssertionError('foreign origin was accepted')
                    except HTTPError as exc:
                        assert exc.code == 403
            # Unknown host key and wrong client key must not establish a tunnel.
            for identity, hosts in ((root / 'client', bad_known), (root / 'wrong-client', known)):
                bad = TunnelConfig(host='127.0.0.1', user='newsrs-test', identity=identity, known_hosts=hosts,
                                   ssh_port=ssh_port, local_port=local_port, server_port=backend_port)
                try:
                    with open_tunnel(bad, readiness_timeout=10):
                        raise AssertionError('invalid identity accepted')
                except TunnelError:
                    pass
            class FakeHealth(BaseHTTPRequestHandler):
                redirect = True
                def do_GET(self):
                    if self.redirect:
                        self.send_response(302)
                        self.send_header('Location', f'http://127.0.0.1:{backend_port}/api/v1/health')
                        self.end_headers()
                        return
                    body = b'{"status":"ok","service":"newsrs-backend"}'
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                def log_message(self, *_args):
                    pass
            with HTTPServer(('127.0.0.1', 0), FakeHealth) as occupied:
                fake_thread = threading.Thread(target=occupied.serve_forever, daemon=True)
                fake_thread.start()
                assert not _healthy(occupied.server_port), 'health check followed a redirect'
                FakeHealth.redirect = False
                occupied_config = TunnelConfig(host='127.0.0.1', user='newsrs-test', identity=root / 'client',
                    known_hosts=known, ssh_port=ssh_port, local_port=occupied.server_port, server_port=backend_port)
                try:
                    try:
                        with open_tunnel(occupied_config, readiness_timeout=10):
                            raise AssertionError('occupied listener accepted despite fake health')
                    except TunnelError:
                        pass
                finally:
                    occupied.shutdown()
                    fake_thread.join(timeout=2)
            assert admitted and any(admitted) and any(not result for result in admitted)
            assert destinations and all(target == ('127.0.0.1', backend_port) for target in destinations)
            print(json.dumps({'ok': True, 'ssh_client': 'OpenSSH', 'server': 'Paramiko ' + paramiko.__version__,
                              'loopback_only': True, 'ephemeral_keys': True, 'known_host_verified': True,
                              'wrong_host_rejected': True, 'wrong_key_rejected': True,
                              'occupied_port_with_fake_health_rejected': True,
                              'health_redirect_rejected': True,
                              'backend_health_and_ui': True, 'article_source_mutation': not args.sessions_only,
                              'auth_browser':browser_result if args.auth_browser else None, 'sessions_only':args.sessions_only,
                              'foreign_origin_rejected': not args.sessions_only, 'real_tailnet_or_user_credentials': False,
                              'system_configuration_changed': False}))
        finally:
            stop.set(); ssh_listener.close()
            if service.poll() is None:
                service.terminate()
                try: service.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    service.kill(); service.wait(timeout=5)
            listening.join(timeout=2)
            for worker in handlers: worker.join(timeout=1)


if __name__ == '__main__':
    main()
