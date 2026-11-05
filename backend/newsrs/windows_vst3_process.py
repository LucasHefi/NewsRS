"""Internal Windows realtime VST3 process experiment; not an isolation boundary.

Only explicitly trusted, pinned binaries may be supplied. This does not stage
complete plugin bundles, constrain native code, or expose an application API.
"""
from contextlib import ExitStack
import ctypes
from ctypes import wintypes
import math
import os
from pathlib import Path
import queue
import re
import struct
import subprocess
import sys
import threading

from newsrs.vst3_process import Vst3Error
from newsrs.vst3_parameters import normalize_parameters

_LAUNCHER = r'''
import os, subprocess, sys, threading
if sys.stdin.buffer.readline(6) != b'start\n': raise SystemExit(2)
p = subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL, bufsize=0, close_fds=True)
def write_all(fd, data):
 view=memoryview(data)
 while view:
  n=os.write(fd,view)
  if n<=0:raise OSError('short pipe write')
  view=view[n:]
def forward_input():
 try:
  while True:
   block=os.read(sys.stdin.fileno(),65536)
   if not block:break
   write_all(p.stdin.fileno(),block)
 except OSError:pass
 finally:
  try:p.stdin.close()
  except OSError:pass
write_all(sys.stdout.fileno(), b'NRSI' + p.pid.to_bytes(4, 'little'))
threading.Thread(target=forward_input,daemon=True).start()
try:
 while True:
  block=os.read(p.stdout.fileno(),65536)
  if not block:break
  write_all(sys.stdout.fileno(),block)
finally:
 p.stdout.close()
sys.exit(p.wait())
'''

# Keep verified file handles alive if termination cannot be confirmed. This is
# intentionally fail-closed until process exit; no native code is sandboxed.
_unconfirmed_inputs = []


def _open_job_process(job, pid):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    kernel.IsProcessInJob.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x00100000 | 0x1000, False, pid)
    if not handle: raise OSError('Nelze sledovat proces efektu.')
    member = wintypes.BOOL()
    if (not kernel.IsProcessInJob(handle, job._handle, ctypes.byref(member)) or not member.value
            or kernel.WaitForSingleObject(handle, 0) != 0x102):
        kernel.CloseHandle(handle)
        raise OSError('Proces efektu nelze bezpečně sledovat.')
    return kernel, handle


class WindowsVst3Process:
    """Bounded request/reply adapter for a trusted Windows native effect."""
    def __init__(self, host, plugin, class_id, *, parameters=None, realtime=True,
                 startup_timeout=20, block_timeout=.1, plugin_bundle=None):
        if sys.platform != 'win32' or realtime is not True:
            raise Vst3Error('Tento experiment vyžaduje průběžný režim Windows.')
        if not isinstance(class_id, str) or not re.fullmatch(r'[0-9A-Fa-f]{32}', class_id):
            raise Vst3Error('Neplatný identifikátor třídy VST3.')
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not 0 < x <= limit
               for x, limit in ((startup_timeout, 120), (block_timeout, 1))):
            raise Vst3Error('Neplatný časový limit efektu.')
        try: params = normalize_parameters(parameters if parameters is not None else [])
        except ValueError as error: raise Vst3Error(str(error)) from None
        from newsrs.windows_yue_inputs import verified_inputs
        from newsrs.windows_process_job import WindowsProcessJob
        self.block_timeout = block_timeout
        self._stack = ExitStack(); self._process = None; self._job = None; self._native = None; self._lock = threading.RLock()
        self._launch_attempted = False; self._native_pid = None; self.termination_confirmed = None; self._finished = False
        try:
            paths, _ = self._stack.enter_context(verified_inputs({'engine':host, 'model':plugin},
                required_names=frozenset({'engine', 'model'})))
            plugin_argument = paths['model']
            if plugin_bundle is not None:
                bundle = Path(plugin_bundle)
                expected_binary = bundle / 'Contents' / 'x86_64-win' / (bundle.stem + '.vst3')
                if (not bundle.is_absolute() or '..' in bundle.parts or bundle.suffix.lower() != '.vst3'
                        or os.path.normcase(str(expected_binary)) != os.path.normcase(str(paths['model']))):
                    raise Vst3Error('Neplatná cesta k VST3 balíku.')
                plugin_argument = bundle
            self._job = WindowsProcessJob()
            mode = ('--realtime-configured=' if params else '--realtime=') + class_id.upper()
            self._launch_attempted = True
            self._process = self._job.start_cooperative([sys.executable, '-I', '-u', '-c', _LAUNCHER,
                str(paths['engine']), str(plugin_argument), mode], stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, bufsize=0, close_fds=True)
            identity = self._exchange(b'', 8, startup_timeout)
            if identity[:4] != b'NRSI': raise Vst3Error('Nelze sledovat proces efektu.')
            self._native_pid = struct.unpack('<I', identity[4:])[0]
            self._native = _open_job_process(self._job, self._native_pid)
            header = self._exchange(b'', 12, startup_timeout)
            if header[:8] != (b'NRSV3\x05\x00\x00' if params else b'NRSV3\x04\x00\x00'):
                raise Vst3Error('Hostitel VST3 vrátil neplatnou hlavičku.')
            self.latency_frames = struct.unpack('<I', header[8:])[0]
            if self.latency_frames > 480000: raise Vst3Error('Nahlášená latence je příliš vysoká.')
            if params:
                encoded = struct.pack('<I', len(params)) + b''.join(struct.pack('<Id', p['id'], p['value']) for p in params)
                if self._exchange(encoded, 4, startup_timeout) != struct.pack('<I', len(params)):
                    raise Vst3Error('Efekt nepotvrdil parametry.')
        except Exception:
            self.close(graceful=False)
            raise

    def _exchange(self, payload, size, timeout):
        process = self._process
        if process is None or process.poll() is not None: raise Vst3Error('Proces efektu neběží.')
        result = queue.Queue(maxsize=1)
        def exchange():
            try:
                pending = memoryview(payload)
                while pending:
                    count = os.write(process.stdin.fileno(), pending)
                    if count <= 0: raise OSError('short write')
                    pending = pending[count:]
                data = bytearray()
                while len(data) < size:
                    block = os.read(process.stdout.fileno(), size - len(data))
                    if not block: raise OSError('unexpected EOF')
                    data.extend(block)
                result.put(bytes(data))
            except (OSError, ValueError): result.put(None)
        threading.Thread(target=exchange, daemon=True, name='newsrs-windows-vst3-io').start()
        try: value = result.get(timeout=timeout)
        except queue.Empty: raise Vst3Error('Efekt neodpověděl v časovém limitu.') from None
        if value is None: raise Vst3Error('Spojení s efektem selhalo.')
        return value

    def process_block(self, samples: bytes, *, timeout=None):
        if (not isinstance(samples, bytes) or not 8 <= len(samples) <= 4096 or len(samples) % 8
                or any(not math.isfinite(v[0]) for v in struct.iter_unpack('<f', samples))):
            raise Vst3Error('Neplatný stereo blok efektu.')
        timeout = self.block_timeout if timeout is None else timeout
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= self.block_timeout:
            raise Vst3Error('Neplatný časový limit zvukového bloku.')
        with self._lock:
            try:
                count = len(samples) // 8
                result = self._exchange(struct.pack('<I', count) + samples, 4 + len(samples), timeout)
                if result[:4] != struct.pack('<I', count) or any(not math.isfinite(v[0]) for v in struct.iter_unpack('<f', result[4:])):
                    raise Vst3Error('Efekt vrátil neplatný zvukový blok.')
                return result[4:]
            except Exception:
                self.close(graceful=False)
                raise

    def abort(self): self.close(graceful=False)

    def close(self, *, graceful=True):
        with self._lock:
            if self._finished: return
            self._finished = True
            process, self._process = self._process, None
            failure = False
            if process is not None and graceful:
                try:
                    if process.poll() is None:
                        if os.write(process.stdin.fileno(), struct.pack('<I', 0)) != 4:
                            raise OSError('Incomplete termination request')
                        process.stdin.close()
                        process.wait(timeout=3)
                    failure = process.returncode != 0
                except (OSError, subprocess.SubprocessError): failure = True
            job, self._job = self._job, None
            if job is not None:
                try: job.close()
                except OSError: failure = True
            if process is not None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    failure = True
                    try:
                        process.kill(); process.wait(timeout=5)
                    except (OSError, subprocess.SubprocessError): pass
                except OSError:
                    failure = True
                for stream in (process.stdin, process.stdout):
                    try:
                        if stream and not stream.closed: stream.close()
                    except OSError: failure = True
            native, self._native = self._native, None
            if native is not None:
                kernel, handle = native
                try: exited = kernel.WaitForSingleObject(handle, 5000) == 0
                except OSError: exited = False
                if exited and not failure:
                    kernel.CloseHandle(handle); self._stack.close(); self.termination_confirmed = True
                else:
                    # Retain the handles until this process ends if termination
                    # cannot be observed. Never claim successful cleanup.
                    _unconfirmed_inputs.append((self._stack, kernel, handle)); self.termination_confirmed = False
                    failure = True
            elif self._launch_attempted:
                _unconfirmed_inputs.append((self._stack, None, None)); self.termination_confirmed = False; failure = True
            else:
                self._stack.close()
            if failure and graceful: raise Vst3Error('Proces efektu neskončil úspěšně.')

    def __enter__(self): return self
    def __exit__(self, kind, _error, _traceback): self.close(graceful=kind is None)
