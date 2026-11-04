"""Experimental bounded VST3 child process, isolated on Linux.

This is a low-level building block, not a user-facing effect chain. Native
plugins are untrusted code; the wrapper runs them in a fresh restricted
namespace. No persistence or modification of a track occurs here.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from newsrs import vst3_flatpak
from newsrs.vst3_parameters import normalize_parameters


class Vst3Error(Exception):
    pass


_MAGIC = b'NRSV3\x02\x00\x00'
_MAX_LATENCY_FRAMES = 480_000
_LIST_MAGIC = b'NRSV3L\x01\x00'
_PARAM_MAGIC = b'NRSV3P\x01\x00'
_CONFIGURED_MAGIC = b'NRSV3\x03\x00\x00'
_REALTIME_MAGIC = b'NRSV3\x04\x00\x00'
_REALTIME_CONFIGURED_MAGIC = b'NRSV3\x05\x00\x00'
_MAX_PARAMETERS = 1024
_CLASS_ID = re.compile(r'[0-9A-Fa-f]{32}\Z')
_GUARD = r'''
import os, socket, stat, sys
from pathlib import Path
effect=Path(sys.argv[2])
safe = (os.getuid()==0 and os.environ.get('HOME')=='/tmp'
        and not any(os.environ.get(x) for x in ('DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS',
            'DBUS_SYSTEM_BUS_ADDRESS','PULSE_SERVER','PIPEWIRE_REMOTE','PIPEWIRE_RUNTIME_DIR'))
        and not any(Path(p).exists() for p in ('/run/user/0/bus','/run/user/0/doc',
            '/run/dbus/system_bus_socket','/dev/snd','/dev/dri','/dev/nvidia0','/guard-leak'))
        and not any(Path('/home').iterdir()) and effect.parent==Path('/effect')
        and Path('/work/vst3-host').is_file() and effect.exists())
with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
 probe.settimeout(.5)
 safe=safe and probe.connect_ex(('127.0.0.1',int(sys.argv[3])))!=0
for path in ('/usr',str(effect)):
 try:
  if Path(path).is_dir():fd=os.open(path+'/newsrs-vst3-write-test',os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
  else:fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW)
  os.close(fd);safe=False
 except OSError:pass
try:
 fd=os.open('/work/vst3-host',os.O_WRONLY|os.O_NOFOLLOW);os.close(fd);safe=False
except OSError:pass
for fd in os.listdir('/proc/self/fd'):
 if int(fd)>2:
  try:os.readlink('/proc/self/fd/'+fd);safe=False
  except FileNotFoundError:pass
if not safe:
 os.write(1,b'NRSV3_GUARD_REJECTED')
 raise SystemExit(97)
os.execv('/work/vst3-host',['/work/vst3-host',str(effect),sys.argv[1]])
'''


def _validate_path(value, *, plugin=False):
    try:
        path = Path(value).expanduser()
        if path.is_symlink():
            raise OSError
        path = path.resolve(strict=True)
        info = path.stat()
        if plugin:
            if path.suffix.lower() != '.vst3' or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise OSError
            if any(ord(ch)<32 or ord(ch)==127 for ch in path.name):
                raise OSError
        elif not stat.S_ISREG(info.st_mode) or not os.access(path, os.X_OK):
            raise OSError
        return path
    except (TypeError, ValueError, OSError, RuntimeError):
        raise Vst3Error('Soubor hostitele nebo VST3 efekt není dostupný.') from None


def _command(host: Path, plugin: Path, class_id: str, *, test_port: int,
             leak: Path | None = None, share_network: bool = False):
    operation = class_id
    if isinstance(class_id, str) and class_id.startswith(('--parameters=', '--configured=', '--realtime=', '--realtime-configured=')):
        prefix, identifier = class_id.split('=', 1)
        operation = prefix + '=' + identifier.upper() if _CLASS_ID.fullmatch(identifier) else None
    elif isinstance(class_id, str) and _CLASS_ID.fullmatch(class_id):
        operation = class_id.upper()
    elif class_id != '--list':
        operation = None
    if operation is None:
        raise Vst3Error('Neplatný identifikátor třídy VST3.')
    if vst3_flatpak.in_flatpak():
        try:
            return vst3_flatpak.command(host, plugin, operation, test_port=test_port, leak=leak, share_network=share_network)
        except (OSError, ValueError):
            raise Vst3Error('Oddělený VST3 proces Flatpaku není dostupný.') from None
    bubblewrap = '/usr/bin/bwrap'
    if not Path(bubblewrap).is_file():
        raise Vst3Error('Izolace bubblewrap není dostupná.')
    cmd = [bubblewrap, '--die-with-parent', '--unshare-all', '--new-session', '--uid', '0', '--gid', '0',
           '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--ro-bind', '/lib', '/lib',
           '--ro-bind', '/lib64', '/lib64', '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/tmp',
           '--tmpfs', '/run', '--tmpfs', '/home', '--tmpfs', '/var', '--tmpfs', '/etc',
           '--dir', '/work', '--dir', '/effect', '--ro-bind', str(host), '/work/vst3-host',
           '--ro-bind', str(plugin), '/effect/' + plugin.name]
    if share_network:
        cmd.append('--share-net')
    if leak is not None:
        cmd.extend(['--ro-bind', str(leak), '/guard-leak'])
    cmd.extend(['--clearenv', '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'HOME', '/tmp',
                '--setenv', 'LANG', 'C.UTF-8', '--chdir', '/tmp', '/usr/bin/python3', '-I', '-S', '-c', _GUARD,
                operation, '/effect/' + plugin.name, str(test_port)])
    return cmd


def _io(fd: int, *, length: int = 0, data: bytes | None = None, timeout: float):
    deadline = time.monotonic() + timeout
    remaining = memoryview(data) if data is not None else None
    result = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_WRITE if remaining is not None else selectors.EVENT_READ)
        while (remaining is not None and len(remaining)) or (remaining is None and len(result) < length):
            left = deadline - time.monotonic()
            if left <= 0 or not selector.select(left):
                raise Vst3Error('Efekt neodpověděl v časovém limitu.')
            try:
                if remaining is None:
                    block = os.read(fd, length - len(result))
                    if not block:
                        raise Vst3Error('Proces efektu skončil před dokončením.')
                    result.extend(block)
                else:
                    count = os.write(fd, remaining)
                    if count <= 0:
                        raise Vst3Error('Proces efektu nepřijal zvuk.')
                    remaining = remaining[count:]
            except BlockingIOError:
                continue
            except OSError:
                raise Vst3Error('Spojení s procesem efektu selhalo.') from None
    return bytes(result)


def _await_clean_eof(fd: int, timeout: float):
    """Wait briefly for all writers to close; reject trailing protocol data."""
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise Vst3Error('Efekt neukončil svůj proces.')
            try:
                if os.read(fd, 1):
                    raise Vst3Error('Efekt vrátil neplatný seznam tříd.')
                return
            except BlockingIOError:
                continue


def _stop(process: subprocess.Popen):
    if process.poll() is None:
        try: os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError: pass
        try: process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try: os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            process.wait(timeout=3)
    if process.stdin: process.stdin.close()
    if process.stdout: process.stdout.close()


def _observed_exit(process: subprocess.Popen | None):
    """Wait briefly for an already failing child to report its exit status."""
    if process is None: return None
    code = process.poll()
    if code is not None: return code
    try: return process.wait(timeout=.25)
    except subprocess.TimeoutExpired: return None


def isolation_negative_control(host, plugin, class_id) -> bool:
    """Ensure a deliberate leak is refused before the plugin or host runs."""
    if sys.platform != 'linux':
        raise Vst3Error('Tento experiment podporuje pouze Linux.')
    host, plugin = _validate_path(host), _validate_path(plugin, plugin=True)
    if vst3_flatpak.in_flatpak():
        marker = host.parent / vst3_flatpak.MARKER
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sentinel:
            sentinel.bind(('127.0.0.1', 0)); sentinel.listen(4)
            for kwargs, expected in (({'leak': marker}, b'NRSV3_GUARD_REJECTED'),
                                     ({'share_network': True}, b'NRSV3_GUARD_NETWORK')):
                try:
                    result = subprocess.run(_command(host, plugin, class_id, test_port=sentinel.getsockname()[1], **kwargs),
                                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, timeout=15, check=False)
                except (OSError, subprocess.TimeoutExpired, Vst3Error):
                    return False
                if result.returncode != 97 or result.stdout != expected:
                    return False
        return True
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-guard-') as directory:
        leak = Path(directory) / 'marker'; leak.write_text('synthetic')
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sentinel:
            sentinel.bind(('127.0.0.1', 0)); sentinel.listen(4)
            for kwargs in ({'leak': leak}, {'share_network': True}):
                try:
                    result = subprocess.run(_command(host, plugin, class_id, test_port=sentinel.getsockname()[1], **kwargs),
                                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, timeout=10, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    return False
                if result.returncode != 97 or result.stdout != b'NRSV3_GUARD_REJECTED':
                    return False
        return True


def scan_vst3_classes(host, plugin, *, timeout: float = 20) -> list[dict[str, str]]:
    """Enumerate declared audio classes in the same guarded child, not in the API process."""
    if sys.platform != 'linux':
        raise Vst3Error('Tento experiment podporuje pouze Linux.')
    if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 300:
        raise Vst3Error('Neplatný časový limit efektu.')
    host, plugin = _validate_path(host), _validate_path(plugin, plugin=True)
    if not isolation_negative_control(host, plugin, '--list'):
        raise Vst3Error('Kontrola izolace efektu selhala; efekt nebyl spuštěn.')
    process = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sentinel:
            sentinel.bind(('127.0.0.1', 0)); sentinel.listen(1)
            process = subprocess.Popen(_command(host, plugin, '--list', test_port=sentinel.getsockname()[1]),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                close_fds=True, start_new_session=True, bufsize=0)
            os.set_blocking(process.stdout.fileno(), False)
            deadline = time.monotonic() + timeout
            def take(length):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise Vst3Error('Načtení seznamu efektů překročilo časový limit.')
                return _io(process.stdout.fileno(), length=length, timeout=remaining)
            if take(len(_LIST_MAGIC)) != _LIST_MAGIC:
                raise Vst3Error('Efekt vrátil neplatný seznam tříd.')
            count = struct.unpack('<I', take(4))[0]
            if count > 512:
                raise Vst3Error('Balík obsahuje příliš mnoho tříd.')
            found = []
            identifiers = set()
            for _ in range(count):
                identifier = take(32).decode('ascii').upper()
                if not _CLASS_ID.fullmatch(identifier) or identifier in identifiers:
                    raise Vst3Error('Efekt vrátil neplatný identifikátor třídy.')
                identifiers.add(identifier)
                fields = []
                for _ in range(3):
                    size = struct.unpack('<I', take(4))[0]
                    if size > 1024:
                        raise Vst3Error('Efekt vrátil příliš dlouhý údaj.')
                    value = take(size).decode('utf-8')
                    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                        raise Vst3Error('Efekt vrátil neplatný údaj.')
                    fields.append(value)
                if not fields[0]:
                    raise Vst3Error('Efekt nemá název.')
                found.append({'class_id': identifier, 'name': fields[0], 'vendor': fields[1], 'version': fields[2]})
            try:
                process.wait(timeout=max(.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise Vst3Error('Načtení seznamu efektů překročilo časový limit.') from None
            if process.returncode != 0:
                raise Vst3Error('Načtení seznamu efektů selhalo.')
            _await_clean_eof(process.stdout.fileno(), max(.01, min(1, deadline - time.monotonic())))
            return found
    except (OSError, UnicodeError, struct.error):
        raise Vst3Error('Seznam efektů nelze bezpečně načíst.') from None
    finally:
        if process is not None:
            _stop(process)


def scan_vst3_parameters(host, plugin, class_id: str, *, timeout: float = 20) -> list[dict]:
    """Read bounded parameter metadata in a fresh guarded native process."""
    if sys.platform != 'linux' or not isinstance(class_id, str) or not _CLASS_ID.fullmatch(class_id):
        raise Vst3Error('Neplatná třída nebo nepodporovaný systém.')
    if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 300:
        raise Vst3Error('Neplatný časový limit efektu.')
    host, plugin = _validate_path(host), _validate_path(plugin, plugin=True)
    operation = '--parameters=' + class_id.upper()
    if not isolation_negative_control(host, plugin, operation):
        raise Vst3Error('Kontrola izolace efektu selhala; efekt nebyl spuštěn.')
    process = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sentinel:
            sentinel.bind(('127.0.0.1', 0)); sentinel.listen(1)
            process = subprocess.Popen(_command(host, plugin, operation, test_port=sentinel.getsockname()[1]),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                close_fds=True, start_new_session=True, bufsize=0)
            os.set_blocking(process.stdout.fileno(), False)
            deadline = time.monotonic() + timeout
            def take(length):
                remaining = deadline - time.monotonic()
                if remaining <= 0: raise Vst3Error('Načtení parametrů překročilo časový limit.')
                return _io(process.stdout.fileno(), length=length, timeout=remaining)
            if take(len(_PARAM_MAGIC)) != _PARAM_MAGIC: raise Vst3Error('Efekt vrátil neplatný seznam parametrů.')
            count = struct.unpack('<I', take(4))[0]
            if count > _MAX_PARAMETERS: raise Vst3Error('Efekt obsahuje příliš mnoho parametrů.')
            found = []; identifiers = set()
            for _ in range(count):
                identifier, steps, flags, default, current = struct.unpack('<Iiidd', take(28))
                if (identifier in identifiers or not 0 <= steps <= 1_000_000 or flags < 0
                        or not math.isfinite(default) or not 0 <= default <= 1
                        or not math.isfinite(current) or not 0 <= current <= 1):
                    raise Vst3Error('Efekt vrátil neplatný parametr.')
                identifiers.add(identifier); fields = []
                for _ in range(2):
                    size = struct.unpack('<I', take(4))[0]
                    if size > 1024: raise Vst3Error('Efekt vrátil příliš dlouhý údaj.')
                    value = take(size).decode('utf-8')
                    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value): raise Vst3Error('Efekt vrátil neplatný údaj.')
                    fields.append(value)
                if not fields[0]: raise Vst3Error('Parametr nemá název.')
                found.append({'id': identifier, 'steps': steps, 'flags': flags, 'default': default, 'current': current,
                              'title': fields[0], 'unit': fields[1],
                              'editable': bool(flags & 1) and not bool(flags & (2 | 16 | 32768))})
            try: process.wait(timeout=max(.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired: raise Vst3Error('Načtení parametrů překročilo časový limit.') from None
            if process.returncode != 0: raise Vst3Error('Načtení parametrů selhalo.')
            _await_clean_eof(process.stdout.fileno(), max(.01, min(1, deadline - time.monotonic())))
            return found
    except Vst3Error:
        if _observed_exit(process) == 25:
            raise Vst3Error('Efekt vrátil neplatný počet parametrů nebo překročil limit hostitele. Zkuste aktuální verzi hostitele.') from None
        raise
    except (OSError, UnicodeError, struct.error):
        raise Vst3Error('Parametry efektu nelze bezpečně načíst.') from None
    finally:
        if process is not None: _stop(process)


class IsolatedVst3Process:
    """One explicit stereo effect; partial output must never be published on failure."""
    def __init__(self, host, plugin, class_id: str, *, parameters=None, startup_timeout: float = 20,
                 block_timeout: float | None = None, realtime: bool = False):
        if sys.platform != 'linux':
            raise Vst3Error('Tento experiment podporuje pouze Linux.')
        self.host = _validate_path(host)
        self.plugin = _validate_path(plugin, plugin=True)
        if not isinstance(class_id, str) or not _CLASS_ID.fullmatch(class_id):
            raise Vst3Error('Neplatný identifikátor třídy VST3.')
        if type(realtime) is not bool:
            raise Vst3Error('Neplatný režim efektu.')
        if block_timeout is None:
            block_timeout = .1 if realtime else 5
        if realtime and (not isinstance(block_timeout, (int, float)) or not 0 < block_timeout <= 1):
            raise Vst3Error('Neplatný časový limit průběžného efektu.')
        self.class_id = class_id
        self.realtime = realtime
        try: parameters = normalize_parameters(parameters if parameters is not None else [])
        except ValueError as error: raise Vst3Error(str(error)) from None
        operation = (('--realtime-configured=' if parameters else '--realtime=') + class_id if realtime
                     else '--configured=' + class_id if parameters else class_id)
        if any(not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 300
               for value in (startup_timeout, block_timeout)):
            raise Vst3Error('Neplatný časový limit efektu.')
        self.block_timeout = block_timeout
        self.process = None
        self._lock = threading.RLock()
        if not isolation_negative_control(self.host, self.plugin, operation):
            raise Vst3Error('Kontrola izolace efektu selhala; efekt nebyl spuštěn.')
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sentinel:
                sentinel.bind(('127.0.0.1', 0)); sentinel.listen(1)
                self.process = subprocess.Popen(_command(self.host, self.plugin, operation,
                    test_port=sentinel.getsockname()[1]), stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True, bufsize=0)
                os.set_blocking(self.process.stdin.fileno(), False)
                os.set_blocking(self.process.stdout.fileno(), False)
                expected_magic = (_REALTIME_CONFIGURED_MAGIC if parameters else _REALTIME_MAGIC) if realtime else (_CONFIGURED_MAGIC if parameters else _MAGIC)
                if _io(self.process.stdout.fileno(), length=len(expected_magic), timeout=startup_timeout) != expected_magic:
                    raise Vst3Error('Hostitel VST3 má neplatnou nebo starší verzi; sestavte aktuálního hostitele.')
                self.latency_frames = struct.unpack('<I', _io(self.process.stdout.fileno(), length=4, timeout=startup_timeout))[0]
                if self.latency_frames > _MAX_LATENCY_FRAMES:
                    raise Vst3Error('Nahlášená latence efektu přesahuje povolený limit.')
                if parameters:
                    encoded = struct.pack('<I', len(parameters)) + b''.join(struct.pack('<Id', item['id'], item['value']) for item in parameters)
                    _io(self.process.stdin.fileno(), data=encoded, timeout=startup_timeout)
                    if struct.unpack('<I', _io(self.process.stdout.fileno(), length=4, timeout=startup_timeout))[0] != len(parameters):
                        raise Vst3Error('Efekt nepotvrdil parametry.')
        except OSError:
            self.close(graceful=False)
            raise Vst3Error('Proces efektu nelze spustit.') from None
        except Exception as error:
            code = _observed_exit(self.process) if isinstance(error, Vst3Error) else None
            self.close(graceful=False)
            if code == 23:
                raise Vst3Error('Efekt během zpracování změnil hlášenou latenci; zpracování bylo zastaveno.') from None
            raise

    def process_block(self, samples: bytes, *, timeout: float | None = None) -> bytes:
        with self._lock:
            if timeout is not None and (not self.realtime or not isinstance(timeout, (int, float))
                                        or not math.isfinite(timeout) or not 0 < timeout <= self.block_timeout):
                raise Vst3Error('Neplatný časový limit zvukového bloku.')
            return self._process_block(samples, timeout=timeout)

    def _process_block(self, samples: bytes, *, timeout=None) -> bytes:
        if not isinstance(samples, bytes) or not 8 <= len(samples) <= 4096 or len(samples) % 8:
            raise Vst3Error('Neplatný stereo blok efektu.')
        if any(not math.isfinite(value[0]) for value in struct.iter_unpack('<f', samples)):
            raise Vst3Error('Zvukový blok obsahuje neplatné hodnoty.')
        if self.process is None or self.process.poll() is not None:
            raise Vst3Error('Proces efektu neběží.')
        count = len(samples) // 8
        try:
            deadline = time.monotonic() + (timeout if timeout is not None else self.block_timeout) if self.realtime else None
            def remaining():
                if deadline is None:
                    return self.block_timeout
                left = deadline - time.monotonic()
                if left <= 0:
                    raise Vst3Error('Efekt neodpověděl v časovém limitu.')
                return left
            _io(self.process.stdin.fileno(), data=struct.pack('<I', count) + samples, timeout=remaining())
            header = _io(self.process.stdout.fileno(), length=4, timeout=remaining())
            if struct.unpack('<I', header)[0] != count:
                raise Vst3Error('Efekt vrátil neplatnou velikost zvukového bloku.')
            result = _io(self.process.stdout.fileno(), length=len(samples), timeout=remaining())
            if any(not math.isfinite(value[0]) for value in struct.iter_unpack('<f', result)):
                raise Vst3Error('Efekt vrátil neplatné zvukové hodnoty.')
            return result
        except Exception as error:
            code = (self.process.poll() if self.realtime else _observed_exit(self.process)) if isinstance(error, Vst3Error) else None
            if self.realtime:
                self._abort_realtime()
            else:
                self.close(graceful=False)
            if code == 23:
                raise Vst3Error('Efekt během zpracování změnil hlášenou latenci; zpracování bylo zastaveno.') from None
            raise

    def _abort_realtime(self):
        """Stop a failed child promptly and reap it outside the audio caller."""
        process, self.process = self.process, None
        if process is None:
            return
        if process.poll() is None:
            try: os.killpg(process.pid, signal.SIGKILL)
            except OSError: pass
        def reap():
            try: _stop(process)
            except (OSError, subprocess.SubprocessError): pass
        try:
            threading.Thread(target=reap, name='newsrs-vst3-reaper', daemon=True).start()
        except RuntimeError:
            reap()

    def abort(self):
        """Fail a realtime session without waiting for plugin shutdown."""
        with self._lock:
            if self.realtime:
                self._abort_realtime()
            else:
                self._close(graceful=False)

    def close(self, *, graceful: bool = True):
        with self._lock:
            return self._close(graceful=graceful)

    def _close(self, *, graceful: bool = True):
        if self.process is None:
            return
        process, self.process = self.process, None
        failure = None
        if graceful and process.poll() is None:
            try:
                _io(process.stdin.fileno(), data=struct.pack('<I', 0), timeout=1)
                process.wait(timeout=3)
            except (Vst3Error, subprocess.TimeoutExpired) as error:
                failure = error
        if graceful and process.poll() != 0:
            failure = failure or Vst3Error('Proces efektu neskončil úspěšně.')
        _stop(process)
        if failure is not None:
            raise Vst3Error('Proces efektu neskončil úspěšně; výstup nepoužívejte.') from None

    def __enter__(self): return self
    def __exit__(self, exc_type, _exc, _traceback): self.close(graceful=exc_type is None)
