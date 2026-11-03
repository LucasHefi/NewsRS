"""Experimental loopback audio bridge to the scoped Unix agent API.

Run as a standalone Python file inside the same isolated network namespace as
its media client. It does not start OBS or provide authentication on loopback.
The audio-scoped token is read once from standard input, never from arguments.
"""
import argparse
import getpass
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import stat
import struct
import sys
import threading
import warnings
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import UUID

TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
PATH = re.compile(r'/api/v1/playlist/entries/([0-9a-f-]{36})/audio\Z', re.ASCII)
RANGE = re.compile(r'bytes=(\d{0,12})-(\d{0,12})\Z', re.ASCII)
CONTENT_RANGE = re.compile(r'bytes (\d+)-(\d+)/(\d+)\Z', re.ASCII)
UNSATISFIED = re.compile(r'bytes \*/(\d+)\Z', re.ASCII)
ETAG = re.compile(r'"[0-9a-f]{64}"\Z', re.ASCII)
MAX_AUDIO = 128 * 1024 * 1024
MAX_CLIENTS = 4


def checked_socket(path: Path):
    parent = path.parent.lstat()
    info = path.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077
        or not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise OSError('unsafe socket')
    return info.st_dev, info.st_ino


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path):
        super().__init__('127.0.0.1', timeout=8)
        self.path = path

    def connect(self):
        before = checked_socket(self.path)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(str(self.path))
            cred = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
            _, uid, _ = struct.unpack('3i', cred)
            if uid != os.getuid() or checked_socket(self.path) != before:
                raise OSError('unsafe socket peer')
            self.sock = sock
        except Exception:
            sock.close()
            raise


class BridgeServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    request_queue_size = 8
    allow_reuse_address = False

    def __init__(self, port: int, socket_path: Path, token: str):
        self.socket_path = socket_path
        self.token = token
        self.slots = threading.BoundedSemaphore(MAX_CLIENTS)
        super().__init__(('127.0.0.1', port), Handler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(8)
        return connection, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, _request, _client_address):
        # Never log paths, tokens, request data, or upstream error bodies.
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'NewsRSAudioBridge'
    sys_version = ''

    def log_message(self, *_args):
        pass

    def error_response(self, status, extra=None):
        self.send_response_only(status)
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        if extra:
            self.send_header('Content-Range', extra)
        self.end_headers()
        self.close_connection = True

    def do_HEAD(self):
        self.forward()

    def do_GET(self):
        self.forward()

    def handle_expect_100(self):
        self.error_response(417)
        return False

    def forward(self):
        started = False
        try:
            peer = ipaddress.ip_address(self.client_address[0])
            if not peer.is_loopback:
                return self.error_response(403)
            hosts = self.headers.get_all('Host', [])
            port = self.server.server_port
            if hosts not in ([f'127.0.0.1:{port}'], [f'localhost:{port}']):
                return self.error_response(403)
            if ('Origin' in self.headers or 'Sec-Fetch-Site' in self.headers or 'Sec-Fetch-Mode' in self.headers
                or 'Authorization' in self.headers or 'Cookie' in self.headers
                or 'Forwarded' in self.headers or any(key.lower().startswith('x-forwarded-') for key in self.headers)
                or 'Transfer-Encoding' in self.headers or self.headers.get_all('Content-Length', []) not in ([], ['0'])):
                return self.error_response(403)
            match = PATH.fullmatch(self.path)
            if not match or str(UUID(match.group(1))) != match.group(1):
                return self.error_response(404)
            ranges = self.headers.get_all('Range', [])
            if len(ranges) > 1:
                return self.error_response(400)
            if ranges:
                bounds = RANGE.fullmatch(ranges[0])
                if not bounds or not any(bounds.groups()):
                    return self.error_response(400)
            if_ranges = self.headers.get_all('If-Range', [])
            if len(if_ranges) > 1 or (if_ranges and not ETAG.fullmatch(if_ranges[0])):
                return self.error_response(400)
            headers = {'Authorization': 'Bearer ' + self.server.token, 'Host': '127.0.0.1', 'Connection': 'close'}
            if ranges: headers['Range'] = ranges[0]
            if if_ranges: headers['If-Range'] = if_ranges[0]
            upstream = UnixConnection(self.server.socket_path)
            try:
                upstream.request(self.command, self.path, headers=headers)
                response = upstream.getresponse()
                if response.status in (404, 409):
                    return self.error_response(response.status)
                if response.status == 416:
                    value = response.getheader('Content-Range', '')
                    found = UNSATISFIED.fullmatch(value)
                    return self.error_response(416, value if found and int(found.group(1)) <= MAX_AUDIO else None)
                if response.status not in (200, 206) or response.getheader('Transfer-Encoding') is not None:
                    return self.error_response(502)
                lengths = response.headers.get_all('Content-Length', [])
                if len(lengths) != 1 or not re.fullmatch(r'\d{1,9}', lengths[0]):
                    return self.error_response(502)
                length = int(lengths[0])
                etag = response.getheader('ETag', '')
                if not 0 < length <= MAX_AUDIO or not ETAG.fullmatch(etag) or response.getheader('Content-Type', '').split(';', 1)[0].strip().lower() != 'audio/wav':
                    return self.error_response(502)
                content_range = response.getheader('Content-Range')
                if response.status == 206:
                    found = CONTENT_RANGE.fullmatch(content_range or '')
                    if not found:
                        return self.error_response(502)
                    start, end, total = map(int, found.groups())
                    if end < start or end >= total or total > MAX_AUDIO or end - start + 1 != length:
                        return self.error_response(502)
                elif content_range is not None:
                    return self.error_response(502)
                self.send_response_only(response.status)
                started = True
                for key, value in (('Content-Type', 'audio/wav'), ('Content-Length', str(length)), ('Accept-Ranges', 'bytes'),
                                   ('ETag', etag), ('Cache-Control', 'private, no-store'), ('X-Content-Type-Options', 'nosniff'),
                                   ('Cross-Origin-Resource-Policy', 'same-origin'), ('Connection', 'close')):
                    self.send_header(key, value)
                if content_range: self.send_header('Content-Range', content_range)
                self.end_headers(); self.close_connection = True
                if self.command == 'GET':
                    remaining = length
                    while remaining:
                        chunk = response.read(min(65536, remaining))
                        if not chunk: break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            finally:
                upstream.close()
        except (OSError, ValueError, struct.error, http.client.HTTPException):
            if not started and not self.wfile.closed:
                try: self.error_response(502)
                except OSError: pass
            self.close_connection = True

    def do_POST(self): self.error_response(405)
    def do_PUT(self): self.error_response(405)
    def do_DELETE(self): self.error_response(405)


def main():
    parser = argparse.ArgumentParser(description='Experimentální lokální předání schváleného audia přes unixový socket.')
    parser.add_argument('--socket', required=True, type=Path)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--allow-local-clients', required=True, action='store_true',
                        help='Povolit lokálním procesům tohoto síťového prostoru číst schválené audio.')
    args = parser.parse_args()
    if not sys.platform.startswith('linux') or not 0 <= args.port <= 65535:
        parser.error('Vyžaduje Linux a platný port.')
    try:
        if sys.stdin.isatty():
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                token = getpass.getpass('Token pro audio: ')
        else:
            raw = sys.stdin.buffer.readline(46)
            if not raw.endswith(b'\n') or len(raw) != 44:
                raise ValueError('invalid token')
            token = raw[:-1].decode('ascii')
        if not TOKEN.fullmatch(token): raise ValueError('invalid token')
        checked_socket(args.socket)
        server = BridgeServer(args.port, args.socket, token)
    except (OSError, ValueError, UnicodeError, EOFError, getpass.GetPassWarning):
        print('Most nelze bezpečně spustit.', file=sys.stderr)
        return 2
    print(json.dumps({'url': f'http://127.0.0.1:{server.server_port}', 'scope': 'approved-audio'}), flush=True)
    try:
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
