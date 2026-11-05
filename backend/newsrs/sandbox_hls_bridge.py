"""Local, opt-in OBS HLS bridge for approved NewsRS playlist entries.

The listener is unauthenticated loopback, just like sandbox_audio_bridge: run
it in the media client's network namespace only when local access is intended.
Two distinct scoped agent tokens are read from standard input, never argv.
"""
import argparse
from collections import OrderedDict
import getpass
import hashlib
import http.client
import io
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import warnings
import wave
from uuid import UUID

# The script may be run with -I -S inside the media namespace.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_audio_bridge import (BridgeServer, Handler, UnixConnection, TOKEN, ETAG,
                                  MAX_AUDIO, checked_socket)
from parent_death import stop_when_parent_exits
from ffmpeg_audio import hls_encode_command
from sandbox_live_audio import stream_live
from sandbox_live_vst3 import LiveEffectClient
from sandbox_playback_lease import LeaseProblem, PlaybackLease, PipePlaybackLease

MAX_PLAYLIST_BYTES = 2 * 1024 * 1024
MAX_OUTPUT_BYTES = 32 * 1024 * 1024
MAX_FRAMES = (MAX_AUDIO - 44) // 4
MAX_TOTAL_FRAMES = 24 * 60 * 60 * 48000
MAX_SNAPSHOTS = 256
SEGMENT = re.compile(r'/hls/(0|[1-9][0-9]{0,18})/(0|[1-9][0-9]{0,3})/([0-9a-f-]{36})\.ts\Z', re.ASCII)


class BridgeError(Exception):
    def __init__(self, status=502):
        self.status = status


def canonical(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def request_agent(server, path, token, method='GET', limit=MAX_PLAYLIST_BYTES):
    pipe_client = getattr(server, 'pipe_client', None)
    if pipe_client is not None:
        return request_pipe_agent(pipe_client, path, token, method, limit)
    connection = UnixConnection(server.socket_path)
    try:
        connection.request(method, path, headers={'Authorization': 'Bearer ' + token,
                           'Host': '127.0.0.1', 'Connection': 'close'})
        response = connection.getresponse()
        if response.status in (404, 409):
            raise BridgeError(response.status)
        if response.status != 200 or response.getheader('Transfer-Encoding') is not None:
            raise BridgeError()
        lengths = response.headers.get_all('Content-Length', [])
        if len(lengths) != 1 or not re.fullmatch(r'\d{1,9}', lengths[0]):
            raise BridgeError()
        length = int(lengths[0])
        if not 0 < length <= limit:
            raise BridgeError()
        headers = {key.lower(): value for key, value in response.getheaders()}
        body = b'' if method == 'HEAD' else response.read(length + 1)
        if method != 'HEAD' and len(body) != length:
            raise BridgeError()
        return body, headers, length
    except (OSError, http.client.HTTPException, ValueError):
        raise BridgeError() from None
    finally:
        connection.close()


def request_pipe_agent(client, path, token, method='GET', limit=MAX_PLAYLIST_BYTES):
    """Adapt a previously authenticated pipe to the live player's read API."""
    if method == 'GET' and path == '/api/v1/playlist':
        message = {'operation': 'playlist'}
    elif method == 'GET' and path == '/api/v1/playlist/rules':
        message = {'operation': 'rules'}
    elif method in ('GET', 'HEAD'):
        match = re.fullmatch(r'/api/v1/playlist/entries/([0-9a-f-]{36})/audio', path, re.ASCII)
        if match is None or not canonical(match.group(1)):
            raise BridgeError()
        message = {'operation': 'audio_head' if method == 'HEAD' else 'audio', 'entry_id': match.group(1)}
    else:
        raise BridgeError()
    message['headers'] = {'authorization': 'Bearer ' + token}
    body = bytearray()
    def consume(chunk):
        if method == 'HEAD' or len(body) + len(chunk) > limit:
            raise ValueError('Invalid pipe response size')
        body.extend(chunk)
    try:
        response = client.request(message, consume)
        if response.status in (404, 409):
            raise BridgeError(response.status)
        headers = response.headers
        length = headers.get('content-length', '')
        if (response.status != 200 or not isinstance(length, str)
                or not re.fullmatch(r'\d{1,9}', length) or not 0 < int(length) <= limit
                or (method != 'HEAD' and len(body) != int(length))):
            raise BridgeError()
        return bytes(body), headers, int(length)
    except (OSError, ValueError, TypeError, RecursionError):
        raise BridgeError() from None


def snapshot(server, *, allow_empty=False, allow_invalid=False):
    body, headers, _ = request_agent(server, '/api/v1/playlist', server.playlist_token)
    if headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json':
        raise BridgeError()
    try:
        value = json.loads(body)
        revision = value['revision']; entries = value['entries']
        if type(revision) is not int or not 0 <= revision <= 2**63 - 1 or not isinstance(entries, list) or not (0 if allow_empty else 1) <= len(entries) <= 1000:
            raise BridgeError(409)
        result = []; total = 0; seen = set()
        for entry in entries:
            identifier = entry['id']; duration = entry['duration_seconds']
            flags = [entry.get(key) for key in ('approved', 'source_current', 'lyric_current', 'file_present')]
            if (not canonical(identifier) or identifier in seen or type(duration) not in (int, float)
                    or not math.isfinite(duration) or duration <= 0 or not all(type(flag) is bool for flag in flags)):
                raise BridgeError(409)
            valid = all(flags)
            if not allow_invalid and not valid:
                raise BridgeError(409)
            frames = round(duration * 48000)
            if not 1 <= frames <= MAX_FRAMES or abs(duration - frames / 48000) > 1e-8:
                raise BridgeError(409)
            row = (identifier, frames, total)
            result.append((*row, valid) if allow_invalid else row); seen.add(identifier); total += frames
        if total > MAX_TOTAL_FRAMES:
            raise BridgeError(409)
        return revision, tuple(result)
    except (KeyError, TypeError, ValueError, RecursionError, UnicodeError):
        raise BridgeError() from None


def audio(server, identifier, expected_frames, *, head=False):
    path = f'/api/v1/playlist/entries/{identifier}/audio'
    body, headers, length = request_agent(server, path, server.token, 'HEAD' if head else 'GET', MAX_AUDIO)
    etag = headers.get('etag', '')
    if not ETAG.fullmatch(etag) or headers.get('content-type', '').split(';', 1)[0].lower() != 'audio/wav':
        raise BridgeError()
    if not head:
        if hashlib.sha256(body).hexdigest() != etag[1:-1]:
            raise BridgeError()
        try:
            with wave.open(io.BytesIO(body), 'rb') as wav:
                if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes(), wav.getcomptype()) != (2, 2, 48000, expected_frames, 'NONE'):
                    raise BridgeError(409)
                remaining = expected_frames
                while remaining:
                    frames = min(remaining, 16384)
                    if len(wav.readframes(frames)) != frames * 4:
                        raise BridgeError(409)
                    remaining -= frames
        except (wave.Error, EOFError):
            raise BridgeError(409) from None
    return body, etag, length


def live_rules(server):
    body, headers, _ = request_agent(server, '/api/v1/playlist/rules', server.playlist_token, limit=4096)
    if headers.get('content-type', '').split(';', 1)[0].lower() != 'application/json':
        raise BridgeError()
    try:
        value = json.loads(body)
        if (not isinstance(value, dict) or type(value.get('repeat')) is not bool
                or type(value.get('skip_invalid')) is not bool or type(value.get('auto_add_approved')) is not bool
                or type(value.get('revision')) is not int or not 0 <= value['revision'] <= 2**31 - 1):
            raise BridgeError()
        return value['repeat'], value['skip_invalid']
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise BridgeError() from None


def encode(server, pcm, offset_frames):
    command = hls_encode_command(server.ffmpeg, offset_frames)
    try:
        result = subprocess.run(command, input=pcm, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=120, close_fds=True, check=False)
    except (OSError, subprocess.SubprocessError):
        raise BridgeError() from None
    if result.returncode != 0 or not 0 < len(result.stdout) <= MAX_OUTPUT_BYTES:
        raise BridgeError()
    return result.stdout


class HlsServer(BridgeServer):
    def __init__(self, port, socket_path, audio_token, playlist_token, ffmpeg, trace=False, playback_token=None):
        self.playlist_token = playlist_token
        self.ffmpeg = ffmpeg
        self.trace = trace
        self.playback_token = playback_token
        self.encoder_slot = threading.BoundedSemaphore(1)
        self.live_slot = threading.BoundedSemaphore(1)
        self.live_lock = threading.Lock()
        self.live_session = None
        self.live_playback_id = None
        self.live_skip_pending = False
        # Session progress exists only for the lifetime of this bridge. It is
        # deliberately separate from the playback lease and never persisted.
        self.live_checkpoint = None
        self.live_status = {'phase': 'idle', 'entry_id': None, 'skipped': 0, 'last_skipped_entry_id': None}
        self.effect_client = None
        self.effect_on_failure = 'stop'
        self.live_effect_status = {'state': 'disabled', 'latency_frames': None, 'clipped_samples': 0}
        self.effect_session_id = None
        self.effect_bypassed = False
        self.effect_pending = None
        self.stopping = threading.Event()
        self.live_done = threading.Event()
        self.live_done.set()
        self.snapshot_lock = threading.Lock()
        self.manifests = OrderedDict()
        super().__init__(port, socket_path, audio_token)
        self.RequestHandlerClass = HlsHandler

    def remember(self, revision, entries):
        with self.snapshot_lock:
            previous = self.manifests.get(revision)
            if previous is not None and previous != entries:
                raise BridgeError(409)
            self.manifests[revision] = entries
            self.manifests.move_to_end(revision)
            while len(self.manifests) > MAX_SNAPSHOTS:
                self.manifests.popitem(last=False)

    def update_live_effect(self, token, state, latency_frames, clipped_samples):
        with self.live_lock:
            if self.live_session is token:
                self.live_effect_status = {'state': state, 'latency_frames': latency_frames,
                                           'clipped_samples': clipped_samples}
                if state != 'active':
                    self.effect_session_id = None
                    self.effect_pending = None

    def activate_live_effect(self, token, latency_frames, *, bypassed=False):
        with self.live_lock:
            if self.live_session is not token or self.stopping.is_set():
                return False
            self.live_effect_status = {'state': 'active', 'latency_frames': latency_frames, 'clipped_samples': 0}
            self.effect_session_id = secrets.token_hex(16)
            self.effect_bypassed = bypassed
            self.effect_pending = None
            return True

    def effect_control_snapshot(self):
        with self.live_lock:
            if self.live_session is None or self.effect_session_id is None:
                return {'state': 'inactive'}
            return {'state': 'active', 'session_id': self.effect_session_id,
                    'bypassed': self.effect_bypassed, 'pending': self.effect_pending is not None}

    def request_effect_bypass(self, session_id, bypassed):
        with self.live_lock:
            if (self.live_session is None or self.effect_session_id != session_id
                    or self.effect_pending is not None or self.stopping.is_set()):
                return {'state': 'changed'}
            if self.effect_bypassed == bypassed:
                return {'state': 'unchanged'}
            self.effect_pending = bypassed
            return {'state': 'accepted'}

    def effect_target(self, token):
        with self.live_lock:
            if self.live_session is not token or self.effect_session_id is None:
                raise BridgeError(503)
            return self.effect_bypassed if self.effect_pending is None else self.effect_pending

    def begin_effect_reset(self, token, latency_frames, clipped_samples):
        """Atomically preserve any accepted switch while retiring its session."""
        with self.live_lock:
            if self.live_session is not token or self.effect_session_id is None or self.stopping.is_set():
                raise BridgeError(503)
            target = self.effect_bypassed if self.effect_pending is None else self.effect_pending
            self.effect_session_id = None
            self.effect_pending = None
            self.live_playback_id = None
            self.live_skip_pending = False
            self.live_effect_status = {'state': 'resetting', 'latency_frames': latency_frames,
                                       'clipped_samples': clipped_samples}
            self.live_status = {**self.live_status, 'phase': 'resetting', 'entry_id': None}
            return target

    def finish_effect_transition(self, token, bypassed):
        with self.live_lock:
            if self.live_session is token and self.effect_pending is bypassed:
                self.effect_bypassed = bypassed
                self.effect_pending = None

    def issued(self, revision):
        with self.snapshot_lock:
            entries = self.manifests.get(revision)
            if entries is not None:
                self.manifests.move_to_end(revision)
            return entries

    def begin_live(self):
        with self.live_lock:
            if self.stopping.is_set():
                return None
            token = object()
            self.live_session = token
            self.effect_session_id = None
            self.effect_bypassed = False
            self.effect_pending = None
            self.live_done.clear()
            self.live_status = {'phase': 'starting', 'entry_id': None, 'skipped': 0, 'last_skipped_entry_id': None}
            return token

    def update_live(self, token, phase, entry_id=None, skipped=None, last_skipped_entry_id=None):
        with self.live_lock:
            if self.live_session is token:
                if phase == 'sending':
                    # Each occurrence receives a new identity, including a
                    # repeated play of the same playlist entry.
                    self.live_playback_id = secrets.token_hex(16)
                else:
                    self.live_playback_id = None
                self.live_skip_pending = False
                count = self.live_status['skipped'] if skipped is None else skipped
                last = self.live_status['last_skipped_entry_id'] if last_skipped_entry_id is None else last_skipped_entry_id
                self.live_status = {'phase': phase, 'entry_id': entry_id, 'skipped': count, 'last_skipped_entry_id': last}

    def checkpoint_live(self, token, revision, entries, consumed, deferred, played_any, interrupted):
        with self.live_lock:
            if self.live_session is token:
                self.live_checkpoint = (revision, entries, frozenset(consumed), frozenset(deferred), played_any, interrupted)

    def resume_live(self, token, initial):
        with self.live_lock:
            if self.live_session is not token:
                raise BridgeError(503)
            checkpoint = self.live_checkpoint
            if checkpoint is not None and not live_playlist_compatible(checkpoint[0], checkpoint[1], initial):
                raise BridgeError(409)
            return checkpoint

    def end_live(self, token):
        with self.live_lock:
            if self.live_session is token:
                if self.live_status['phase'] not in ('failed', 'busy'):
                    self.live_status = {'phase': 'idle', 'entry_id': None, 'skipped': 0, 'last_skipped_entry_id': None}
                self.live_session = None
                self.effect_session_id = None
                self.effect_pending = None
                self.live_playback_id = None
                self.live_skip_pending = False
                self.live_done.set()

    def control_snapshot(self):
        with self.live_lock:
            if self.live_status['phase'] != 'sending' or self.live_playback_id is None:
                return {'state': 'idle'}
            return {'state': 'playing', 'entry_id': self.live_status['entry_id'],
                    'playback_id': self.live_playback_id, 'skip_pending': self.live_skip_pending}

    def effect_snapshot(self):
        with self.live_lock:
            return dict(self.live_effect_status)

    def request_skip(self, playback_id):
        with self.live_lock:
            if (self.live_status['phase'] != 'sending' or self.live_playback_id != playback_id
                    or self.live_skip_pending):
                return {'state': 'changed'}
            self.live_skip_pending = True
            return {'state': 'accepted'}

    def consume_skip(self, token):
        with self.live_lock:
            if self.live_session is not token or not self.live_skip_pending:
                return False
            self.live_skip_pending = False
            self.live_playback_id = None
            self.live_status = {**self.live_status, 'phase': 'starting', 'entry_id': None}
            return True

    def request_stop(self):
        with self.live_lock:
            self.stopping.set()

    def read_live(self):
        with self.live_lock:
            return dict(self.live_status)


def serve_control(server, fd):
    """Serve the supervising backend over its inherited, private socket pair."""
    channel = socket.socket(fileno=fd)
    try:
        channel.settimeout(.5)
        while not server.stopping.is_set():
            try:
                raw = channel.recv(1025)
            except socket.timeout:
                continue
            if not raw:
                break
            try:
                request = json.loads(raw)
                if request == {'op': 'snapshot'}:
                    result = server.control_snapshot()
                elif request == {'op': 'effect'}:
                    result = server.effect_snapshot()
                elif request == {'op': 'effect-control'}:
                    result = server.effect_control_snapshot()
                elif (isinstance(request, dict) and set(request) == {'op', 'session_id', 'bypassed'}
                      and request['op'] == 'effect-bypass' and isinstance(request['session_id'], str)
                      and re.fullmatch(r'[0-9a-f]{32}', request['session_id']) and type(request['bypassed']) is bool):
                    result = server.request_effect_bypass(request['session_id'], request['bypassed'])
                elif (isinstance(request, dict) and set(request) == {'op', 'playback_id'}
                      and request['op'] == 'skip' and isinstance(request['playback_id'], str)
                      and re.fullmatch(r'[0-9a-f]{32}', request['playback_id'])):
                    result = server.request_skip(request['playback_id'])
                else:
                    result = {'state': 'invalid'}
            except (ValueError, UnicodeError, RecursionError):
                result = {'state': 'invalid'}
            channel.sendall(json.dumps(result, separators=(',', ':')).encode())
    except OSError:
        pass
    finally:
        channel.close()


def append_compatible(revision, entries, current):
    """Only unchanged snapshots or exactly one revision per appended entry."""
    current_revision, current_entries = current
    added = len(current_entries) - len(entries)
    return (added >= 0 and current_revision - revision == added
            and current_entries[:len(entries)] == entries)


def live_playlist_compatible(revision, entries, current):
    """Allow versioned edits while refusing rollback or changed track identity."""
    current_revision, current_entries = current
    if current_revision < revision:
        return False
    old = tuple((row[0], row[1]) for row in entries)
    new = tuple((row[0], row[1]) for row in current_entries)
    if current_revision == revision:
        return old == new
    previous_frames = dict(old)
    return all(identifier not in previous_frames or previous_frames[identifier] == frames
               for identifier, frames in new)


class HlsHandler(Handler):
    def do_GET(self):
        if self.path in ('/hls/index.m3u8', '/live/audio.ts', '/live/status') or SEGMENT.fullmatch(self.path):
            return self.hls()
        return self.forward()

    def do_HEAD(self):
        if self.path.startswith(('/hls/', '/live/')):
            return self.error_response(405)
        return self.forward()

    def hls(self):
        try:
            if not ipaddress.ip_address(self.client_address[0]).is_loopback:
                return self.error_response(403)
            port = self.server.server_port
            if self.headers.get_all('Host', []) not in ([f'127.0.0.1:{port}'], [f'localhost:{port}']):
                return self.error_response(403)
            if ('Origin' in self.headers or 'Sec-Fetch-Site' in self.headers or 'Sec-Fetch-Mode' in self.headers
                or 'Authorization' in self.headers or 'Cookie' in self.headers or 'Forwarded' in self.headers
                or any(key.lower().startswith('x-forwarded-') for key in self.headers)
                or 'Transfer-Encoding' in self.headers or self.headers.get_all('Content-Length', []) not in ([], ['0'])):
                return self.error_response(403)
            if self.path == '/live/status':
                return self.send_body(json.dumps(self.server.read_live()).encode('ascii'), 'application/json')
            if self.path == '/live/audio.ts':
                if not self.server.live_slot.acquire(blocking=False):
                    return self.error_response(503)
                token = self.server.begin_live()
                if token is None:
                    self.server.live_slot.release()
                    return self.error_response(503)
                lease = None
                try:
                    initial = snapshot(self.server, allow_empty=True, allow_invalid=True)
                    initial_rules = live_rules(self.server)
                    if not initial_rules[1] and any(not row[3] for row in initial[1]):
                        raise BridgeError(409)
                    checkpoint = self.server.resume_live(token, initial)
                    if self.server.playback_token is not None:
                        pipe_client = getattr(self.server, 'pipe_client', None)
                        lease = (PipePlaybackLease(pipe_client, self.server.playback_token) if pipe_client is not None
                                 else PlaybackLease(self.server.socket_path, self.server.playback_token))
                        lease.acquire()
                    if self.server.stopping.is_set():
                        return self.error_response(503)
                    return stream_live(self, initial, snapshot, audio, live_playlist_compatible, live_rules, token, BridgeError, lease, checkpoint)
                except LeaseProblem as error:
                    self.server.update_live(token, 'busy' if error.kind == 'busy' else 'failed')
                    return self.error_response(409 if error.kind == 'busy' else 502)
                except BridgeError as error:
                    self.server.update_live(token, 'failed')
                    return self.error_response(error.status)
                except Exception:
                    self.server.update_live(token, 'failed')
                    raise
                finally:
                    if lease is not None:
                        lease.close()
                    self.server.end_live(token)
                    self.server.live_slot.release()
            if self.server.trace:
                match = SEGMENT.fullmatch(self.path)
                print('NEWSRS_TRACE ' + json.dumps({'event': 'segment' if match else 'manifest',
                      'index': int(match[2]) if match else None, 'monotonic': time.monotonic()}), file=sys.stderr, flush=True)
            current = snapshot(self.server)
            revision, entries = current
            if self.path == '/hls/index.m3u8':
                self.server.remember(revision, entries)
                lines = ['#EXTM3U', '#EXT-X-VERSION:3', f'#EXT-X-TARGETDURATION:{math.ceil(max(row[1] for row in entries) / 48000)}',
                         '#EXT-X-MEDIA-SEQUENCE:0']
                for index, (identifier, frames, _) in enumerate(entries):
                    lines.extend((f'#EXTINF:{frames / 48000:.6f},', f'/hls/{revision}/{index}/{identifier}.ts'))
                lines.append('#EXT-X-ENDLIST')
                return self.send_body(('\n'.join(lines) + '\n').encode(), 'application/vnd.apple.mpegurl')
            match = SEGMENT.fullmatch(self.path)
            requested_revision, index, identifier = int(match[1]), int(match[2]), match[3]
            issued = self.server.issued(requested_revision)
            if issued is None and requested_revision == revision:
                issued = entries
            if (not canonical(identifier) or issued is None or index >= len(issued) or issued[index][0] != identifier
                    or not append_compatible(requested_revision, issued, current)):
                raise BridgeError(409)
            if not self.server.encoder_slot.acquire(blocking=False):
                raise BridgeError(503)
            try:
                pcm, etag, length = audio(self.server, identifier, issued[index][1])
                segment = encode(self.server, pcm, issued[index][2])
                if not append_compatible(requested_revision, issued, snapshot(self.server)):
                    raise BridgeError(409)
                _, after_etag, after_length = audio(self.server, identifier, issued[index][1], head=True)
                if (after_etag, after_length) != (etag, length) or not append_compatible(requested_revision, issued, snapshot(self.server)):
                    raise BridgeError(409)
                return self.send_body(segment, 'video/mp2t')
            finally:
                self.server.encoder_slot.release()
        except BridgeError as error:
            return self.error_response(error.status)
        except (OSError, ValueError, TypeError, http.client.HTTPException):
            return self.error_response(502)

    def send_body(self, body, content_type):
        self.send_response_only(200)
        for key, value in (('Content-Type', content_type), ('Content-Length', str(len(body))),
                           ('Cache-Control', 'private, no-store'), ('X-Content-Type-Options', 'nosniff'),
                           ('Cross-Origin-Resource-Policy', 'same-origin'), ('Connection', 'close')):
            self.send_header(key, value)
        self.end_headers(); self.close_connection = True
        try:
            self.wfile.write(body)
        except OSError:
            self.close_connection = True


def read_token(prompt):
    if sys.stdin.isatty():
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            value = getpass.getpass(prompt)
    else:
        raw = sys.stdin.buffer.readline(46)
        if not raw.endswith(b'\n') or len(raw) != 44:
            raise ValueError('invalid token')
        value = raw[:-1].decode('ascii')
    if not TOKEN.fullmatch(value):
        raise ValueError('invalid token')
    return value


def main():
    parser = argparse.ArgumentParser(description='Experimentální místní HLS most pro schválený playlist.')
    parser.add_argument('--socket', type=Path, required=True)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--ffmpeg', type=Path, default=Path('/usr/bin/ffmpeg'))
    parser.add_argument('--allow-local-clients', required=True, action='store_true')
    parser.add_argument('--trace', action='store_true', help='Zapsat anonymní diagnostiku načítání segmentů.')
    parser.add_argument('--coordinate-playback', action='store_true', help='Použít oddělený token pro koordinaci přehrávačů.')
    parser.add_argument('--parent-pid', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--control-fd', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--effect-fd', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--effect-on-failure', choices=('stop', 'dry'), default='stop', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not sys.platform.startswith('linux') or not 0 <= args.port <= 65535 or not args.ffmpeg.is_absolute():
        parser.error('Vyžaduje Linux, absolutní cestu k FFmpeg a platný port.')
    try:
        if args.parent_pid is not None:
            stop_when_parent_exits(args.parent_pid)
        audio_token = read_token('Audio token: ')
        playlist_token = read_token('Playlist token: ')
        playback_token = read_token('Playback token: ') if args.coordinate_playback else None
        tokens = [value for value in (audio_token, playlist_token, playback_token) if value is not None]
        if len(set(tokens)) != len(tokens) or not args.ffmpeg.is_file() or not os.access(args.ffmpeg, os.X_OK):
            raise ValueError('invalid settings')
        checked_socket(args.socket)
        server = HlsServer(args.port, args.socket, audio_token, playlist_token, args.ffmpeg, args.trace, playback_token)
        if args.effect_fd is not None:
            if args.effect_fd < 3 or args.effect_fd == args.control_fd:
                raise ValueError('invalid effect descriptor')
            server.effect_client = LiveEffectClient(socket.socket(fileno=args.effect_fd))
            server.effect_on_failure = args.effect_on_failure
            server.live_effect_status = {'state': 'ready', 'latency_frames': None, 'clipped_samples': 0}
        elif args.effect_on_failure != 'stop':
            raise ValueError('effect failure policy without effect')
        if args.control_fd is not None:
            if args.control_fd < 3:
                raise ValueError('invalid control descriptor')
            threading.Thread(target=serve_control, args=(server, args.control_fd), daemon=True).start()
    except (OSError, ValueError, RuntimeError, UnicodeError, EOFError, getpass.GetPassWarning):
        print('HLS most nelze bezpečně spustit.', file=sys.stderr)
        return 2
    def terminate(_signum, _frame):
        server.request_stop()
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, terminate)
    print(json.dumps({'url': f'http://127.0.0.1:{server.server_port}/hls/index.m3u8', 'scope': 'approved-playlist-hls'}), flush=True)
    try:
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.request_stop()
        server.live_done.wait(timeout=6)
        if server.effect_client is not None:
            server.effect_client.abort()
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
