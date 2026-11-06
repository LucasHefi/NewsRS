"""Experimental presentation-only bridge to the scoped Unix agent API.

Starts no OBS. HTTP clients in this network namespace are not authenticated;
the explicitly selected scene and its current media are readable by them.
"""
import argparse
import getpass
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import socketserver
import stat
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID
import warnings

# The bridge is also run directly with Python's isolated mode.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from parent_death import stop_when_parent_exits

TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
RANGE = re.compile(r'bytes=(\d{0,12})-(\d{0,12})\Z', re.ASCII)
CONTENT_RANGE = re.compile(r'bytes (\d+)-(\d+)/(\d+)\Z', re.ASCII)
UNSATISFIED = re.compile(r'bytes \*/(\d+)\Z', re.ASCII)
ASSET = re.compile(r'/api/v1/visual/assets/([0-9a-f-]{36})/content\Z', re.ASCII)
MAX_MEDIA = 1024**3
MAX_JSON = 512 * 1024
TYPES = {'image/png', 'image/jpeg', 'image/webp', 'video/mp4', 'video/webm'}
CSP = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; media-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"


def canonical(value):
    try: return str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError): return False


def checked_socket(path: Path):
    parent, info = path.parent.lstat(), path.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077
        or not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise OSError('unsafe socket')
    return info.st_dev, info.st_ino


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('127.0.0.1', timeout=8)
        self.path = path

    def connect(self):
        before = checked_socket(self.path)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(8); sock.connect(str(self.path))
            _, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
            if uid != os.getuid() or checked_socket(self.path) != before: raise OSError('unsafe peer')
            self.sock = sock
        except Exception:
            sock.close(); raise


def static_file(folder: Path, name: str, *, allow_hardlinks: bool = False) -> bytes:
    fd = os.open(folder / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid not in (0, os.getuid()) or before.st_mode & 0o022
                or (not allow_hardlinks and before.st_nlink != 1) or not 0 < before.st_size <= 2 * 1024**2):
            raise OSError('unsafe static file')
        data = bytearray()
        while chunk := os.read(fd, min(65536, 2 * 1024**2 + 1 - len(data))):
            data.extend(chunk)
            if len(data) > 2 * 1024**2: raise OSError('static file too large')
        after = os.fstat(fd)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) or len(data) != before.st_size:
            raise OSError('static file changed')
        return bytes(data)
    finally:
        os.close(fd)


def safe_scene(value, scene_id):
    if not isinstance(value, dict) or value.get('id') != scene_id or type(value.get('revision')) is not int or not 1 <= value['revision'] <= 1000000 or value.get('transition') not in ('cut', 'fade'):
        raise ValueError('invalid scene')
    items = value.get('items')
    if not isinstance(items, list) or len(items) > 100: raise ValueError('invalid items')
    clean = []
    for item in items:
        if (not isinstance(item, dict) or not canonical(item.get('asset_id')) or item.get('media_type') not in TYPES
            or type(item.get('duration_seconds')) is not int or not 2 <= item['duration_seconds'] <= 600
            or item.get('fit') not in ('contain', 'cover') or not isinstance(item.get('title'), str) or len(item['title']) > 200
            or not isinstance(item.get('caption'), str) or len(item['caption']) > 300):
            raise ValueError('invalid item')
        clean.append({key: item[key] for key in ('asset_id', 'media_type', 'duration_seconds', 'fit', 'title', 'caption')})
    overlays = value.get('overlays')
    if not isinstance(overlays, list) or len(overlays) > 10: raise ValueError('invalid overlays')
    clean_overlays = []
    for overlay in overlays:
        if (not isinstance(overlay, dict) or not canonical(overlay.get('asset_id'))
            or overlay.get('media_type') not in ('image/png', 'image/jpeg', 'image/webp', 'video/mp4', 'video/webm')
            or not isinstance(overlay.get('title'), str) or len(overlay['title']) > 200):
            raise ValueError('invalid overlay')
        for key, minimum in (('x_percent', 0), ('y_percent', 0), ('width_percent', 1), ('opacity_percent', 1)):
            if type(overlay.get(key)) is not int or not minimum <= overlay[key] <= 100: raise ValueError('invalid overlay setting')
        clean_overlays.append({key: overlay[key] for key in ('asset_id', 'media_type', 'title', 'x_percent', 'y_percent', 'width_percent', 'opacity_percent')})
    text_layers = value.get('text_layers', [])
    if not isinstance(text_layers, list) or len(text_layers) > 10: raise ValueError('invalid text layers')
    clean_text_layers = []
    for layer in text_layers:
        if (not isinstance(layer, dict) or not isinstance(layer.get('content'), str)
                or not 1 <= len(layer['content']) <= 300 or not layer['content'].strip()
                or any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in layer['content'])
                or not isinstance(layer.get('color'), str) or not re.fullmatch(r'#[0-9A-F]{6}', layer['color'])
                or layer.get('background') not in ('none', 'dark') or layer.get('alignment') not in ('left', 'center', 'right')):
            raise ValueError('invalid text layer')
        for key, minimum, maximum in (('x_percent', 0, 100), ('y_percent', 0, 100), ('width_percent', 1, 100), ('size_percent', 1, 12), ('opacity_percent', 1, 100)):
            if type(layer.get(key)) is not int or not minimum <= layer[key] <= maximum: raise ValueError('invalid text layer setting')
        clean_text_layers.append({key: layer[key] for key in ('content', 'x_percent', 'y_percent', 'width_percent', 'size_percent', 'opacity_percent', 'color', 'background', 'alignment')})
    return {'id': scene_id, 'revision': value['revision'], 'transition': value['transition'], 'items': clean, 'overlays': clean_overlays, 'text_layers': clean_text_layers}


def safe_current(value):
    if not isinstance(value, dict) or 'reported' not in value: raise ValueError('invalid current')
    report = value['reported']
    if report is None: return {'reported': None}
    if (not isinstance(report, dict) or not isinstance(report.get('title'), str) or not 0 < len(report['title']) <= 200
        or not isinstance(report.get('source_title'), str) or len(report['source_title']) > 300
        or type(report.get('reported_at')) not in (int, float) or not math.isfinite(report['reported_at'])
        or report['reported_at'] <= 0):
        raise ValueError('invalid current')
    return {'reported': {'title': report['title'], 'source_title': report['source_title'], 'reported_at': report['reported_at']}}


class BridgeServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    request_queue_size = 8
    allow_reuse_address = False

    def __init__(self, port, socket_path, token, scene_id, files, allow_current):
        self.socket_path, self.token, self.scene_id = socket_path, token, scene_id
        self.files, self.allow_current = files, allow_current
        self.slots = threading.BoundedSemaphore(4)
        super().__init__(('127.0.0.1', port), Handler)

    def get_request(self):
        connection, address = super().get_request(); connection.settimeout(8); return connection, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False): self.shutdown_request(request); return
        try: super().process_request(request, client_address)
        except Exception: self.slots.release(); raise

    def process_request_thread(self, request, client_address):
        try: super().process_request_thread(request, client_address)
        finally: self.slots.release()

    def handle_error(self, *_args): pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'NewsRSVisualBridge'
    sys_version = ''

    def log_message(self, *_args): pass

    def send_bytes(self, status, content=b'', media_type=None, extra=None):
        self._response_started = True
        self.send_response_only(status)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('Connection', 'close')
        if media_type: self.send_header('Content-Type', media_type)
        if extra: self.send_header('Content-Range', extra)
        self.end_headers(); self.close_connection = True
        if self.command == 'GET' and content: self.wfile.write(content)

    def handle_expect_100(self): self.send_bytes(417); return False
    def do_GET(self): self.handle_request()
    def do_HEAD(self): self.handle_request()
    def do_POST(self): self.send_bytes(405)
    def do_PUT(self): self.send_bytes(405)
    def do_DELETE(self): self.send_bytes(405)

    def valid_peer(self):
        host = self.headers.get_all('Host', [])
        accepted = (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
        origin = self.headers.get_all('Origin', [])
        return (ipaddress.ip_address(self.client_address[0]).is_loopback and len(host) == 1 and host[0] in accepted
            and (not origin or origin == [f'http://{host[0]}'])
            and self.headers.get_all('Sec-Fetch-Site', []) in ([], ['none'], ['same-origin'])
            and not any(key.lower() == 'forwarded' or key.lower().startswith('x-forwarded-') for key in self.headers)
            and 'Authorization' not in self.headers and 'Transfer-Encoding' not in self.headers
            and self.headers.get_all('Content-Length', []) in ([], ['0']))

    def handle_request(self):
        self._response_started = False
        try:
            if not self.valid_peer(): return self.send_bytes(403)
            parsed = urlsplit(self.path)
            if parsed.scheme or parsed.netloc or parsed.fragment: return self.send_bytes(404)
            if parsed.path == '/':
                params = parse_qsl(parsed.query, strict_parsing=True, max_num_fields=2, encoding='utf-8', errors='strict')
                allowed = [('newsrs_visual_scene', self.server.scene_id)]
                if params not in (allowed, allowed + [('now_playing', '1')]) or (len(params) == 2 and not self.server.allow_current): return self.send_bytes(404)
                return self.send_bytes(200, self.server.files['visual-output.html'], 'text/html; charset=utf-8')
            if parsed.path in ('/visual.js', '/visual.css') and not parsed.query:
                kind = 'application/javascript; charset=utf-8' if parsed.path.endswith('.js') else 'text/css; charset=utf-8'
                return self.send_bytes(200, self.server.files[parsed.path[1:]], kind)
            scene_path = f'/api/v1/visual/scenes/{self.server.scene_id}'
            if parsed.path == scene_path and not parsed.query:
                return self.json_upstream(scene_path, lambda value: safe_scene(value, self.server.scene_id))
            if parsed.path == '/api/v1/playback/lease/current' and not parsed.query and self.server.allow_current:
                return self.json_upstream(parsed.path, safe_current)
            match = ASSET.fullmatch(parsed.path)
            if not match or not canonical(match.group(1)): return self.send_bytes(404)
            if parsed.query and (not re.fullmatch(r'cycle=\d{1,12}', parsed.query, re.ASCII)): return self.send_bytes(404)
            ranges = self.headers.get_all('Range', [])
            if len(ranges) > 1: return self.send_bytes(400)
            bounds = RANGE.fullmatch(ranges[0]) if ranges else None
            if ranges and (not bounds or not any(bounds.groups())): return self.send_bytes(400)
            self.media_upstream(parsed.path, ranges[0] if ranges else None)
        except (OSError, ValueError, UnicodeError, TypeError, KeyError, RecursionError, struct.error, http.client.HTTPException):
            if not self._response_started and not self.wfile.closed:
                try: self.send_bytes(502)
                except OSError: pass
            self.close_connection = True

    def upstream(self, path, method='GET', byte_range=None):
        connection = UnixConnection(self.server.socket_path)
        headers = {'Authorization': 'Bearer ' + self.server.token, 'Host': '127.0.0.1', 'Connection': 'close', 'Accept-Encoding': 'identity'}
        if byte_range: headers['Range'] = byte_range
        try:
            connection.request(method, path, headers=headers)
            return connection, connection.getresponse()
        except Exception:
            connection.close(); raise

    def json_upstream(self, path, clean):
        connection, response = self.upstream(path)
        try:
            if response.status != 200: return self.send_bytes(404 if response.status == 404 else 502)
            length = response.headers.get_all('Content-Length', [])
            if len(length) != 1 or not length[0].isascii() or not length[0].isdecimal() or not 0 < int(length[0]) <= MAX_JSON:
                raise ValueError('invalid size')
            if response.getheader('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/json' or response.getheader('Content-Encoding', 'identity') != 'identity':
                raise ValueError('invalid type')
            body = response.read(int(length[0]) + 1)
            if len(body) != int(length[0]): raise ValueError('incomplete json')
            result = json.dumps(clean(json.loads(body)), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            return self.send_bytes(200, result, 'application/json; charset=utf-8')
        finally:
            connection.close()

    def media_upstream(self, path, byte_range):
        connection, response = self.upstream(path, method=self.command, byte_range=byte_range)
        started = False
        try:
            if response.status == 416 and byte_range:
                match = UNSATISFIED.fullmatch(response.getheader('Content-Range', ''))
                if not match or not 0 < int(match.group(1)) <= MAX_MEDIA: raise ValueError('invalid range')
                self.send_bytes(416, extra=response.getheader('Content-Range')); return True
            if response.status in (404, 409): self.send_bytes(response.status); return True
            if response.status != (206 if byte_range else 200): raise ValueError('invalid status')
            lengths = response.headers.get_all('Content-Length', [])
            media_types = response.headers.get_all('Content-Type', [])
            if (len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal() or not 0 < int(lengths[0]) <= MAX_MEDIA
                or len(media_types) != 1 or media_types[0].split(';', 1)[0].strip().lower() not in TYPES
                or response.getheader('Content-Encoding', 'identity') != 'identity' or response.getheader('Transfer-Encoding')):
                raise ValueError('invalid media')
            size = int(lengths[0]); content_range = response.getheader('Content-Range')
            if byte_range:
                match = CONTENT_RANGE.fullmatch(content_range or '')
                if not match: raise ValueError('invalid range')
                start, end, total = map(int, match.groups())
                bounds = RANGE.fullmatch(byte_range)
                first, last = bounds.groups()
                expected_start = int(first) if first else max(0, total - int(last))
                expected_end = min(int(last), total - 1) if first and last else total - 1
                if not 0 <= start <= end < total <= MAX_MEDIA or (start, end, size) != (expected_start, expected_end, end - start + 1):
                    raise ValueError('invalid range')
            elif content_range: raise ValueError('unexpected range')
            self._response_started = True
            self.send_response_only(response.status); started = True
            for key, value in (('Content-Type', media_types[0].split(';', 1)[0]), ('Content-Length', str(size)),
                               ('Accept-Ranges', 'bytes'), ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'),
                               ('Cross-Origin-Resource-Policy', 'same-origin'), ('Content-Security-Policy', "default-src 'none'; sandbox"), ('Connection', 'close')):
                self.send_header(key, value)
            if content_range: self.send_header('Content-Range', content_range)
            self.end_headers(); self.close_connection = True
            if self.command == 'GET':
                remaining = size
                while remaining:
                    block = response.read(min(65536, remaining))
                    if not block: break
                    self.wfile.write(block); remaining -= len(block)
            return True
        except Exception:
            if started:
                self.close_connection = True
                return True
            raise
        finally:
            connection.close()


def main():
    parser = argparse.ArgumentParser(description='Místní obrazový most pro jednu scénu.')
    parser.add_argument('--socket', required=True, type=Path)
    parser.add_argument('--dist', required=True, type=Path)
    parser.add_argument('--scene-id', required=True)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--allow-current', action='store_true')
    parser.add_argument('--allow-local-clients', required=True, action='store_true')
    parser.add_argument('--parent-pid', type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not sys.platform.startswith('linux') or not 0 <= args.port <= 65535 or not canonical(args.scene_id):
        parser.error('Vyžaduje Linux, platnou scénu a port.')
    try:
        if args.parent_pid is not None:
            stop_when_parent_exits(args.parent_pid)
        if sys.stdin.isatty():
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                token = getpass.getpass('Token pro obrazovou scénu: ')
        else:
            raw = sys.stdin.buffer.readline(46)
            if not raw.endswith(b'\n') or len(raw) != 44: raise ValueError('invalid token')
            token = raw[:-1].decode('ascii')
        if not TOKEN.fullmatch(token): raise ValueError('invalid token')
        checked_socket(args.socket)
        files = {name: static_file(args.dist, name) for name in ('visual-output.html', 'visual.js', 'visual.css')}
        server = BridgeServer(args.port, args.socket, token, args.scene_id, files, args.allow_current)
    except (OSError, RuntimeError, ValueError, UnicodeError, EOFError, getpass.GetPassWarning):
        print('Obrazový most nelze bezpečně spustit.', file=sys.stderr); return 2
    print(json.dumps({'url': f'http://127.0.0.1:{server.server_port}/?newsrs_visual_scene={args.scene_id}', 'scope': 'visual-scene'}), flush=True)
    try: server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt: pass
    finally: server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
