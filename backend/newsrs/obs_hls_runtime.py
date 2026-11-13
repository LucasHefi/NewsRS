"""User-controlled local lifecycle for the experimental HLS audio bridge."""
from configparser import ConfigParser, Error as ConfigError
import ipaddress
import http.client
import io
import json
import math
import os
from pathlib import Path
import platform
import queue
import re
import select
import secrets
import time
from hashlib import sha256
import shutil
import socket
import stat
import subprocess
import struct
import sys
import sysconfig
import tempfile
import threading
from typing import Literal
from uuid import UUID
import wave

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from newsrs.db import default_database_path
from newsrs.ffmpeg_audio import hls_encode_command
from newsrs.live_vst3_config import LiveVst3Config

router = APIRouter(prefix='/api/v1/obs/hls-bridge', tags=['obs'])
_MANIFEST_LIMIT = 256 * 1024
_SEGMENT = re.compile(r'/hls/(0|[1-9][0-9]{0,15})/(0|[1-9][0-9]{0,3})/([0-9a-f-]{36})\.ts\Z', re.ASCII)


def _manifest_summary(raw: bytes):
    """Summarize only the exact local HLS manifest shape produced by NewsRS."""
    lines = raw.decode('ascii').splitlines()
    if not lines or lines[0] != '#EXTM3U' or lines[-1] != '#EXT-X-ENDLIST' or len(lines) > 2100:
        raise ValueError('invalid manifest')
    revision = None
    seen = set()
    count = 0
    previous = ''
    for line in lines[1:]:
        if not line:
            raise ValueError('invalid manifest')
        if not line.startswith('#'):
            match = _SEGMENT.fullmatch(line)
            if match is None or not previous.startswith('#EXTINF:'):
                raise ValueError('invalid segment')
            segment_revision, index = int(match[1]), int(match[2])
            identifier = match[3]
            duration = float(previous.removeprefix('#EXTINF:').rstrip(','))
            if (segment_revision > 2**53 - 1 or index != count or str(UUID(identifier)) != identifier
                    or identifier in seen or not math.isfinite(duration) or duration <= 0):
                raise ValueError('invalid segment')
            if revision is None:
                revision = segment_revision
            if revision != segment_revision:
                raise ValueError('mixed revisions')
            seen.add(identifier)
            count += 1
            if count > 1000:
                raise ValueError('too many segments')
        previous = line
    if count == 0:
        raise ValueError('empty manifest')
    return {'state': 'ready', 'revision': revision, 'entries': count}


def _inspect_manifest(port: int):
    """Fetch the bridge's own playlist; never request or encode audio."""
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        connection.request('GET', '/hls/index.m3u8', headers={'Host': f'127.0.0.1:{port}', 'Connection': 'close'})
        response = connection.getresponse()
        if response.status == 409:
            return {'state': 'not_ready'}
        length = response.headers.get_all('Content-Length', [])
        if (response.status != 200 or response.getheader('Transfer-Encoding') is not None
                or response.getheader('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/vnd.apple.mpegurl'
                or len(length) != 1 or not re.fullmatch(r'[0-9]{1,6}', length[0])
                or not 0 < int(length[0]) <= _MANIFEST_LIMIT):
            return {'state': 'unavailable'}
        raw = response.read(int(length[0]) + 1)
        if len(raw) != int(length[0]):
            return {'state': 'unavailable'}
        return _manifest_summary(raw)
    except (OSError, http.client.HTTPException, UnicodeError, ValueError, OverflowError):
        return {'state': 'unavailable'}
    finally:
        connection.close()


def _inspect_live(port: int):
    """Read only the bridge's bounded status; no audio or control request."""
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
    try:
        connection.request('GET', '/live/status', headers={'Host': f'127.0.0.1:{port}', 'Connection': 'close'})
        response = connection.getresponse()
        lengths = response.headers.get_all('Content-Length', [])
        if (response.status != 200 or response.getheader('Transfer-Encoding') is not None
                or response.getheader('Content-Type', '').split(';', 1)[0].strip().lower() != 'application/json'
                or len(lengths) != 1 or not re.fullmatch(r'\d{1,4}', lengths[0]) or int(lengths[0]) > 1024):
            return {'state': 'unavailable'}
        length = int(lengths[0])
        raw = response.read(length + 1)
        if len(raw) != length:
            return {'state': 'unavailable'}
        value = json.loads(raw)
        if not isinstance(value, dict) or set(value) != {'phase', 'entry_id', 'skipped', 'last_skipped_entry_id'}:
            return {'state': 'unavailable'}
        phase, entry, skipped, last = value['phase'], value['entry_id'], value['skipped'], value['last_skipped_entry_id']
        if phase not in ('idle', 'starting', 'resetting', 'sending', 'waiting', 'waiting_invalid', 'failed', 'busy') or type(skipped) is not int or not 0 <= skipped <= 1000:
            return {'state': 'unavailable'}
        if phase == 'sending':
            if not isinstance(entry, str) or str(UUID(entry)) != entry:
                return {'state': 'unavailable'}
        elif entry is not None:
            return {'state': 'unavailable'}
        if skipped:
            if not isinstance(last, str) or str(UUID(last)) != last:
                return {'state': 'unavailable'}
        elif last is not None:
            return {'state': 'unavailable'}
        return {'state': 'ready', 'phase': phase, 'entry_id': entry, 'skipped': skipped, 'last_skipped_entry_id': last}
    except (OSError, ValueError, TypeError, RecursionError, UnicodeError, http.client.HTTPException):
        return {'state': 'unavailable'}
    finally:
        connection.close()


class StartInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    allow_local_clients: bool
    ffmpeg_path: str | None = Field(default=None, min_length=1, max_length=4096)
    ffmpeg_source: Literal['system', 'flatpak_runtime'] = 'system'
    live_vst3: LiveVst3Config | None = None

    @model_validator(mode='after')
    def source_matches_path(self):
        if self.ffmpeg_source == 'flatpak_runtime' and self.ffmpeg_path is not None:
            raise ValueError('Pro Flatpak runtime nelze současně zadat cestu k jinému FFmpegu.')
        return self


def local_only(request: Request):
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError:
        peer = None
    forwarded = any(key.lower() == 'forwarded' or key.lower().startswith('x-forwarded-') for key in request.headers)
    if peer is None or not peer.is_loopback or forwarded:
        raise HTTPException(403, 'Ovládání mostu je dostupné jen na tomto počítači.')


def verify_ffmpeg(path: Path) -> bool:
    """Round-trip a synthetic stereo sample through the bridge's actual codec arguments."""
    source = io.BytesIO()
    with wave.open(source, 'wb') as wav:
        wav.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        wav.writeframes(b''.join(struct.pack('<hh',
            int(8192 * math.sin(2 * math.pi * 440 * i / 48000)),
            int(8192 * math.sin(2 * math.pi * 660 * i / 48000))) for i in range(12000)))
    try:
        encoded = subprocess.run(hls_encode_command(path, 0), input=source.getvalue(),
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, close_fds=True)
        transport = encoded.stdout
        if (encoded.returncode != 0 or not 564 <= len(transport) <= 128 * 1024
                or len(transport) % 188 or any(transport[i] != 0x47 for i in range(0, len(transport), 188))):
            return False
        decoded = subprocess.run([str(path), '-nostdin', '-v', 'error', '-protocol_whitelist', 'pipe',
                                  '-f', 'mpegts', '-i', 'pipe:0', '-map', '0:a:0', '-ac', '2',
                                  '-ar', '48000', '-f', 's16le', 'pipe:1'], input=transport,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, close_fds=True)
        pcm = decoded.stdout
        if decoded.returncode != 0 or not 19200 <= len(pcm) <= 128 * 1024 or len(pcm) % 4:
            return False
        samples = tuple(struct.iter_unpack('<hh', pcm))
        # The frequencies distinguish the channels and tolerate AAC phase delay.
        for channel, expected, other in ((0, 440, 660), (1, 660, 440)):
            def magnitude(frequency):
                real = imag = 0.0
                for i, frame in enumerate(samples):
                    angle = 2 * math.pi * frequency * i / 48000
                    real += frame[channel] * math.cos(angle)
                    imag += frame[channel] * math.sin(angle)
                return math.hypot(real, imag) / len(samples)
            if magnitude(expected) < 100 or magnitude(expected) <= magnitude(other) * 2:
                return False
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def find_ffmpeg(requested: str | None) -> Path:
    if requested:
        path = Path(requested)
        if not path.is_absolute() or '\0' in requested:
            raise HTTPException(422, 'Zadejte úplnou cestu k programu FFmpeg.')
    else:
        candidate = shutil.which('ffmpeg')
        if not candidate:
            raise HTTPException(409, 'FFmpeg nebyl nalezen. Nainstalujte jej nebo zadejte jeho úplnou cestu.')
        path = Path(candidate)
    try:
        path = path.resolve(strict=True)
        if not path.is_file() or not os.access(path, os.X_OK):
            raise OSError('not executable')
        result = subprocess.run([str(path), '-version'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=5, close_fds=True, check=False)
        if result.returncode != 0:
            raise OSError('version failed')
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        raise HTTPException(409, 'FFmpeg se nepodařilo spustit. Zkontrolujte jeho instalaci a cestu.') from None
    if not verify_ffmpeg(path):
        raise HTTPException(409, 'FFmpeg nezvládl zkušební převod stereo zvuku do AAC/MPEG-TS a zpět. Zvolte jinou instalaci.')
    return path


def flatpak_ffmpeg_wrapper(directory: Path) -> Path:
    """Create a temporary launcher for the locally installed freedesktop runtime."""
    if platform.machine() != 'x86_64':
        raise HTTPException(409, 'FFmpeg z Flatpak runtime je zatím dostupný pouze pro Linux x86_64.')
    try:
        result = subprocess.run(['/usr/bin/flatpak', 'info', '--show-location',
            'org.freedesktop.Platform/x86_64/26.08'], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=5, check=True)
        lines = result.stdout.splitlines()
        if len(lines) != 1 or not Path(lines[0]).is_absolute():
            raise ValueError('invalid runtime location')
        root = (Path(lines[0]) / 'files').resolve(strict=True)
        loader = (root / 'lib64/ld-linux-x86-64.so.2').resolve(strict=True)
        libraries = (root / 'lib/x86_64-linux-gnu').resolve(strict=True)
        binary = (root / 'bin/ffmpeg').resolve(strict=True)
        if (not all(path.is_relative_to(root) for path in (loader, libraries, binary))
                or not libraries.is_dir() or not loader.is_file() or not binary.is_file()
                or not os.access(loader, os.X_OK) or not os.access(binary, os.X_OK)):
            raise ValueError('runtime components unavailable')
        wrapper = directory / 'ffmpeg'
        content = ('#!/usr/bin/python3\nimport os, sys\n'
                   f'os.execv({str(loader)!r}, [{str(loader)!r}, "--library-path", '
                   f'{str(libraries)!r}, {str(binary)!r}, *sys.argv[1:]])\n')
        fd = os.open(wrapper, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o700)
        with os.fdopen(fd, 'w', encoding='utf-8') as output:
            output.write(content)
        return wrapper
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        raise HTTPException(409, 'Flatpak runtime 26.08 s FFmpegem nebyl nalezen nebo není dostupný.') from None


def flatpak_sandbox_ffmpeg(marker: Path = Path('/.flatpak-info')) -> Path | None:
    """Use the app's own pinned runtime when NewsRS itself is inside Flatpak."""
    try:
        fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        raise HTTPException(409, 'Prostředí Flatpaku nelze ověřit.') from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
            raise ValueError('marker too large')
        raw = os.read(fd, 65537)
        if len(raw) > 65536:
            raise ValueError('marker too large')
        content = raw.decode('utf-8')
        info = ConfigParser(interpolation=None)
        info.read_string(content)
        if (info.get('Application', 'name') != 'io.github.LucasHefi.NewsRS'
                or info.get('Application', 'runtime') != 'runtime/org.freedesktop.Platform/x86_64/26.08'
                or platform.machine() != 'x86_64'):
            raise ValueError('unexpected runtime')
    except (OSError, UnicodeError, ConfigError, KeyError, ValueError):
        raise HTTPException(409, 'Běžící Flatpak nepoužívá očekávaný runtime 26.08 pro NewsRS.') from None
    finally:
        os.close(fd)
    return Path('/usr/bin/ffmpeg')


class _WindowsControl:
    """Bounded request/reply over a supervisor's inherited standard streams."""
    def __init__(self, process):
        self.process = process
        self.closed = False

    def sendall(self, payload):
        from newsrs.windows_bridge_control import parse_control
        if self.closed: raise OSError('Control channel closed')
        message = payload + b'\n'
        parse_control(message)
        self.process.stdin.write(message)
        self.process.stdin.flush()

    def recv(self, limit):
        if self.closed: raise OSError('Control channel closed')
        result = queue.Queue(maxsize=1)
        def read():
            try: result.put((self.process.stdout.readline(limit), None))
            except Exception as error: result.put((None, error))
        threading.Thread(target=read, name='newsrs-windows-control-reply', daemon=True).start()
        try: raw, error = result.get(timeout=2)
        except queue.Empty: raise OSError('Control reply timed out') from None
        if error is not None or not raw or not raw.endswith(b'\n') or len(raw) >= limit:
            raise OSError('Invalid control reply')
        return raw

    def close(self):
        if self.closed: return
        self.closed = True
        try:
            if self.process.stdin and not self.process.stdin.closed:
                self.process.stdin.write(b'stop\n'); self.process.stdin.flush(); self.process.stdin.close()
        except (OSError, ValueError):
            pass


class HlsManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._process = None
        self._port = None
        self._ffmpeg_temp = None
        self._launcher = None
        self._launch_queue = None
        self._control = None
        self._effect_config = None
        self._agent_epoch = secrets.token_hex(16)
        self._agent_seen_process = None

    def _launch(self, command, env, pass_fds=()):
        # PR_SET_PDEATHSIG tracks the creating Linux thread. Keep this one
        # alive across requests, rather than spawning from a request worker.
        if self._launcher is None or not self._launcher.is_alive():
            self._launch_queue = queue.Queue()
            def run():
                while True:
                    item = self._launch_queue.get()
                    if item is None: return
                    args, variables, fds, response = item
                    try:
                        result = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                  stderr=subprocess.DEVNULL, env=variables, close_fds=True, pass_fds=fds)
                        response.put((result, None))
                    except Exception as error:
                        response.put((None, error))
            self._launcher = threading.Thread(target=run, daemon=True, name='newsrs-hls-launcher')
            self._launcher.start()
        result = queue.Queue(maxsize=1)
        self._launch_queue.put((command, env, pass_fds, result))
        process, error = result.get()
        if error is not None:
            raise error
        return process

    def _status(self):
        if self._process is not None and self._process.poll() is not None:
            self._process.wait()
            if self._process.stdout: self._process.stdout.close()
            if self._process.stdin:
                try: self._process.stdin.close()
                except OSError: pass
            self._process = None; self._port = None
            self._effect_config = None
            if self._control is not None:
                self._control.close(); self._control = None
            if self._ffmpeg_temp is not None:
                self._ffmpeg_temp.cleanup(); self._ffmpeg_temp = None
        if self._process is not self._agent_seen_process:
            self._agent_seen_process = self._process
            self._agent_epoch = secrets.token_hex(16)
        return {'status': 'running' if self._process is not None else 'stopped', 'port': self._port}

    def agent_context(self):
        with self._lock:
            state = self._status()
            try:
                db = default_database_path().resolve(strict=True)
                database, directory = db.stat(), db.parent.stat()
                identity = f'{directory.st_dev}:{directory.st_ino}:{database.st_dev}:{database.st_ino}'.encode('ascii')
            except (OSError, ValueError, RuntimeError):
                raise HTTPException(503, 'Datovou složku mostu nelze ověřit.') from None
            return {**state, 'epoch': self._agent_epoch, 'effect_enabled': self._effect_config is not None if state['status']=='running' else None,
                    'dataset_tag': sha256(identity).hexdigest(), 'observed_at': time.time()}

    def agent_apply_if_current(self, *, epoch, dataset_tag, action, start=None,
                               playback_id=None, session_id=None, bypassed=None, deadline=None):
        """Apply a prepared action only to the observed local bridge instance.

        This is an internal primitive, not an agent endpoint: a caller must
        separately implement authorization, approval and durable outcomes.
        The lock covers the identity check and action, including process
        startup and shutdown, so another local request cannot swap instances
        between them. An unavailable control reply is an uncertain outcome.
        """
        with self._lock:
            if deadline is not None and time.time() >= deadline:
                raise HTTPException(409, 'Platnost příkazu vypršela.')
            current = self.agent_context()
            if (not isinstance(epoch, str) or re.fullmatch(r'[0-9a-f]{32}', epoch) is None
                    or not isinstance(dataset_tag, str) or re.fullmatch(r'[0-9a-f]{64}', dataset_tag) is None
                    or not secrets.compare_digest(epoch, current['epoch'])
                    or not secrets.compare_digest(dataset_tag, current['dataset_tag'])):
                raise HTTPException(409, 'Zvukový most nebo datová složka se změnily.')
            if action == 'start':
                if current['status'] != 'stopped' or not isinstance(start, StartInput) or not start.allow_local_clients:
                    raise HTTPException(409, 'Most nelze za těchto podmínek spustit.')
                if start.live_vst3 is not None and not start.live_vst3.confirmed:
                    raise HTTPException(422, 'Použití efektu nebylo potvrzeno.')
                effect = start.live_vst3.model_dump() if start.live_vst3 is not None else None
                return self.start(start.ffmpeg_path, start.ffmpeg_source, effect)
            if action == 'stop':
                if current['status'] != 'running':
                    raise HTTPException(409, 'Most již neběží.')
                return self.stop()
            if action == 'skip':
                if not isinstance(playback_id, str) or re.fullmatch(r'[0-9a-f]{32}', playback_id) is None:
                    raise HTTPException(422, 'Neplatný identifikátor přehrávání.')
                return self.control('skip', playback_id)
            if action == 'effect-bypass':
                if not isinstance(session_id, str) or re.fullmatch(r'[0-9a-f]{32}', session_id) is None or type(bypassed) is not bool:
                    raise HTTPException(422, 'Neplatné nastavení efektu.')
                return self.control('effect-bypass', session_id=session_id, bypassed=bypassed)
            raise HTTPException(422, 'Neznámá akce zvukového mostu.')

    def status(self):
        with self._lock:
            return self._status()

    def check_manifest(self):
        with self._lock:
            status = self._status()
            if status['status'] != 'running':
                return {'state': 'stopped'}
            process, port = self._process, self._port
        result = _inspect_manifest(port)
        with self._lock:
            self._status()
            if self._process is not process or self._port != port:
                return {'state': 'changed'}
        return result

    def check_live(self):
        with self._lock:
            status = self._status()
            if status['status'] != 'running':
                return {'state': 'stopped'}
            process, port = self._process, self._port
        result = _inspect_live(port)
        with self._lock:
            self._status()
            if self._process is not process or self._port != port:
                return {'state': 'changed'}
        return result

    def control(self, operation, playback_id=None, *, session_id=None, bypassed=None):
        # Serialize request/reply pairs and never retry a command after a lost
        # reply: it may already have been accepted by the bridge.
        with self._lock:
            if self._status()['status'] != 'running':
                return {'state': 'stopped'}
            if self._control is None:
                return {'state': 'unavailable'}
            if isinstance(self._control, _WindowsControl) and operation not in ('snapshot', 'skip', 'effect', 'effect-control', 'effect-bypass'):
                return {'state': 'unavailable'}
            payload = {'op': operation}
            if playback_id is not None:
                payload['playback_id'] = playback_id
            if session_id is not None:
                payload['session_id'] = session_id
                payload['bypassed'] = bypassed
            try:
                self._control.sendall(json.dumps(payload, separators=(',', ':')).encode())
                raw = self._control.recv(1025)
                if not raw or len(raw) > 1024:
                    raise ValueError('invalid reply')
                value = json.loads(raw)
                if operation == 'snapshot':
                    valid = (value == {'state': 'idle'} or
                             isinstance(value, dict) and set(value) == {'state', 'entry_id', 'playback_id', 'skip_pending'}
                             and value['state'] == 'playing' and isinstance(value['entry_id'], str)
                             and str(UUID(value['entry_id'])) == value['entry_id']
                             and isinstance(value['playback_id'], str)
                             and re.fullmatch(r'[0-9a-f]{32}', value['playback_id']) is not None
                             and type(value['skip_pending']) is bool)
                elif operation == 'effect':
                    valid = (isinstance(value, dict) and set(value) == {'state', 'latency_frames', 'clipped_samples'}
                             and value['state'] in ('disabled', 'ready', 'resetting', 'active', 'fallback', 'failed')
                             and (value['latency_frames'] is None or type(value['latency_frames']) is int
                                  and 0 <= value['latency_frames'] <= 480000)
                             and type(value['clipped_samples']) is int and 0 <= value['clipped_samples'] <= 2**63 - 1)
                elif operation == 'effect-control':
                    valid = (value == {'state': 'inactive'} or isinstance(value, dict)
                             and set(value) == {'state', 'session_id', 'bypassed', 'pending'}
                             and value['state'] == 'active' and isinstance(value['session_id'], str)
                             and re.fullmatch(r'[0-9a-f]{32}', value['session_id']) is not None
                             and type(value['bypassed']) is bool and type(value['pending']) is bool)
                elif operation == 'effect-bypass':
                    valid = value in ({'state': 'accepted'}, {'state': 'changed'}, {'state': 'unchanged'})
                else:
                    valid = value in ({'state': 'accepted'}, {'state': 'changed'})
                if not valid:
                    raise ValueError('invalid reply')
                return value
            except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
                self._control.close(); self._control = None
                return {'state': 'unavailable'}

    def _start_windows(self, ffmpeg_path: str | None, ffmpeg_source: str = 'system', live_vst3=None):
        """Start the scoped local supervisor on Windows."""
        if sys.platform != 'win32':
            raise HTTPException(409, 'Tento způsob spuštění je určený pro Windows.')
        if ffmpeg_source != 'system' or live_vst3 is not None:
            raise HTTPException(409, 'Tato volba zvukového mostu zatím není na Windows dostupná.')
        with self._lock:
            if self._status()['status'] == 'running':
                return self._status()
            process = None
            try:
                executable = find_ffmpeg(ffmpeg_path)
                root = default_database_path().parent.absolute()
                from newsrs.windows_files import hold_directory, require_private_directory_acl
                try:
                    with hold_directory(root): require_private_directory_acl(root)
                except OSError:
                    raise HTTPException(409, 'Datová složka nemá požadované soukromé zabezpečení. Most nelze spustit; oprávnění aplikace sama nemění.') from None
                env = {key: value for key, value in os.environ.items() if not key.startswith('NEWSRS_AGENT_')}
                env['NEWSRS_DATA_DIR'] = str(root)
                env['NEWSRS_INTERNAL_PYTHON_SITE'] = sysconfig.get_path('purelib')
                bootstrap = ("import runpy,site,sys; site.addsitedir(sys.argv.pop(1)); "
                             "sys.path.insert(0,sys.argv.pop(1)); "
                             "sys.argv=['newsrs.windows_hls_supervisor','--ffmpeg',sys.argv.pop(1)]; "
                             "runpy.run_module('newsrs.windows_hls_supervisor',run_name='__main__')")
                process = subprocess.Popen([sys._base_executable, '-I', '-c', bootstrap,
                    sysconfig.get_path('purelib'), str(Path(__file__).resolve().parents[1]), str(executable)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, close_fds=True)
                lines = queue.Queue(maxsize=1)
                threading.Thread(target=lambda: lines.put(process.stdout.readline(1025)), daemon=True).start()
                try: raw = lines.get(timeout=20)
                except queue.Empty: raise RuntimeError('Supervisor startup timed out') from None
                value = json.loads(raw) if raw and len(raw) <= 1024 else {}
                if value == {'status':'busy'}:
                    raise HTTPException(409, 'Pro tuto datovou složku už běží jiný zvukový most.')
                if (not isinstance(value, dict) or set(value) != {'status', 'port'} or value['status'] != 'running'
                        or type(value['port']) is not int or not 1 <= value['port'] <= 65535 or process.poll() is not None):
                    raise RuntimeError('Supervisor startup failed')
                self._process, self._port = process, value['port']
                self._control = _WindowsControl(process)
                self._effect_config = None
                return self._status()
            except HTTPException:
                if process is not None: self._stop_process(process)
                raise
            except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
                if process is not None: self._stop_process(process)
                raise HTTPException(503, 'Zvukový most se nepodařilo spustit. Ověřte databázi a FFmpeg.') from None

    def start(self, ffmpeg_path: str | None, ffmpeg_source: str = 'system', live_vst3=None):
        if sys.platform == 'win32':
            return self._start_windows(ffmpeg_path, ffmpeg_source, live_vst3)
        if not sys.platform.startswith('linux'):
            raise HTTPException(409, 'Automatické spuštění mostu je zatím dostupné pouze na Linuxu.')
        with self._lock:
            if self._status()['status'] == 'running':
                if live_vst3 != self._effect_config:
                    raise HTTPException(409, 'Most už běží s jiným nastavením efektu. Nejprve ho ukončete.')
                return self._status()
            temporary = None
            try:
                if ffmpeg_source == 'flatpak_runtime':
                    sandbox_ffmpeg = flatpak_sandbox_ffmpeg()
                    if sandbox_ffmpeg is not None:
                        executable = find_ffmpeg(str(sandbox_ffmpeg))
                    else:
                        temporary = tempfile.TemporaryDirectory(prefix='newsrs-ffmpeg-')
                        executable = find_ffmpeg(str(flatpak_ffmpeg_wrapper(Path(temporary.name))))
                elif ffmpeg_source == 'system':
                    executable = find_ffmpeg(ffmpeg_path)
                else:
                    raise HTTPException(422, 'Neznámý zdroj FFmpegu.')
                root = default_database_path().parent.resolve(strict=True)
                env = os.environ.copy()
                for key in tuple(env):
                    if key.startswith('NEWSRS_AGENT_'):
                        env.pop(key)
                env['NEWSRS_DATA_DIR'] = str(root)
                backend = str(Path(__file__).resolve().parents[1])
                env['PYTHONPATH'] = backend + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
                control, child_control = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                try:
                    control.settimeout(2)
                    process = self._launch([sys.executable, '-m', 'newsrs.hls_supervisor', '--parent-pid', str(os.getpid()),
                                            '--ffmpeg', str(executable), '--control-fd', str(child_control.fileno())], env,
                                           (child_control.fileno(),))
                    control.sendall(json.dumps(live_vst3, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
                finally:
                    child_control.close()
                ready, _, _ = select.select([process.stdout], [], [], 15)
                raw = process.stdout.readline(1025) if ready else b''
                value = json.loads(raw) if raw and len(raw) <= 1024 else {}
                if not isinstance(value, dict): value = {}
                if value.get('status') == 'busy':
                    self._stop_process(process)
                    raise HTTPException(409, 'Pro tuto datovou složku už běží jiný HLS most.')
                port = value.get('port')
                if value.get('status') != 'running' or type(port) is not int or not 1 <= port <= 65535 or process.poll() is not None:
                    self._stop_process(process)
                    raise HTTPException(503, 'HLS most se nepodařilo spustit. Ověřte databázi a FFmpeg.')
                self._process, self._port = process, port
                self._effect_config = live_vst3
                self._control, control = control, None
                self._ffmpeg_temp, temporary = temporary, None
                return self._status()
            except HTTPException:
                raise
            except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError):
                if 'process' in locals():
                    self._stop_process(process)
                raise HTTPException(503, 'HLS most se nepodařilo spustit. Ověřte databázi a FFmpeg.') from None
            finally:
                if 'control' in locals() and control is not None:
                    control.close()
                if temporary is not None:
                    temporary.cleanup()

    @staticmethod
    def _stop_process(process):
        if process.poll() is None:
            if process.stdin is not None and not process.stdin.closed:
                try:
                    process.stdin.write(b'stop\n'); process.stdin.flush(); process.stdin.close()
                except (OSError, ValueError):
                    pass
            elif process.stdin is None:
                try: process.terminate()
                except ProcessLookupError: pass
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=4)
        if process.stdout:
            process.stdout.close()
        if process.stdin and not process.stdin.closed:
            try: process.stdin.close()
            except OSError: pass

    def stop(self):
        with self._lock:
            process = self._process
            self._process = None; self._port = None
            self._effect_config = None
            if self._control is not None:
                self._control.close(); self._control = None
            if process is not None:
                self._stop_process(process)
            if self._ffmpeg_temp is not None:
                self._ffmpeg_temp.cleanup(); self._ffmpeg_temp = None
            return self._status()

    def close(self):
        with self._lock:
            self.stop()
            if self._launcher is not None:
                self._launch_queue.put(None)
                self._launcher.join(timeout=5)
                self._launcher = None; self._launch_queue = None


manager = HlsManager()


@router.get('/capabilities')
def bridge_capabilities(request: Request, response: Response):
    local_only(request)
    response.headers['Cache-Control'] = 'private, no-store'
    if sys.platform == 'win32':
        return {'available': True, 'platform': 'windows'}
    return {'available': sys.platform.startswith('linux')}


@router.get('')
def bridge_status(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.status()


@router.get('/agent-context')
def bridge_agent_context(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'private, no-store'
    return manager.agent_context()


@router.get('/check-playlist')
def check_bridge_playlist(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.check_manifest()


@router.get('/live-status')
def bridge_live_status(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.check_live()


class LiveSkipInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    playback_id: str = Field(pattern=r'^[0-9a-f]{32}$', min_length=32, max_length=32)


class LiveEffectBypassInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    session_id: str = Field(pattern=r'^[0-9a-f]{32}$', min_length=32, max_length=32)
    bypassed: bool


@router.get('/live-control')
def bridge_live_control(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.control('snapshot')


@router.get('/live-effect-status')
def bridge_live_effect_status(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.control('effect')


@router.get('/live-effect-control')
def bridge_live_effect_control(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.control('effect-control')


@router.post('/live-effect-bypass')
def bridge_live_effect_bypass(data: LiveEffectBypassInput, request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.control('effect-bypass', session_id=data.session_id, bypassed=data.bypassed)


@router.post('/live-skip')
def bridge_live_skip(data: LiveSkipInput, request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.control('skip', data.playback_id)


@router.post('/start')
def start_bridge(data: StartInput, request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    if data.allow_local_clients is not True:
        raise HTTPException(422, 'Spuštění vyžaduje povolení místního přístupu ke schválenému zvuku.')
    if data.live_vst3 is not None and not data.live_vst3.confirmed:
        raise HTTPException(422, 'Potvrďte použití vybraného efektu v průběžném toku.')
    return manager.start(data.ffmpeg_path, data.ffmpeg_source,
                         data.live_vst3.model_dump() if data.live_vst3 is not None else None)


@router.post('/stop')
def stop_bridge(request: Request, response: Response):
    local_only(request); response.headers['Cache-Control'] = 'no-store'
    return manager.stop()
