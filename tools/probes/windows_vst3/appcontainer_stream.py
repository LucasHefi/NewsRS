"""Incrementally feed a pinned effect inside a disposable hosted AppContainer.

The input pipe is opened by the unrestricted test probe and inherited by its
restricted child. This is an experiment, not an application security boundary.
"""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
import time
from uuid import uuid4


def blocks(payload: bytes):
    result = []
    position = 0
    while position + 4 <= len(payload):
        count = struct.unpack_from('<I', payload, position)[0]
        if count == 0:
            if position + 4 != len(payload) or not result:
                raise ValueError('Invalid end of synthetic stream')
            return result
        if count != 512 or position + 4 + count * 8 > len(payload):
            raise ValueError('Invalid synthetic block')
        end = position + 4 + count * 8
        result.append(payload[position:end]); position = end
    raise ValueError('Missing synthetic stream terminator')


def summarize_timing(response_seconds, late_count, elapsed_seconds):
    if not response_seconds or any(value < 0 for value in response_seconds) or not 0 <= late_count <= len(response_seconds):
        raise ValueError('Invalid timing samples')
    ordered = sorted(response_seconds)
    p95_index = (95 * len(ordered) + 99) // 100 - 1
    return {'blocks':len(ordered), 'nominal_block_ms':round(512 / 48000 * 1000, 3),
            'response_median_ms':round(ordered[len(ordered)//2] * 1000, 3),
            'response_p95_ms':round(ordered[p95_index] * 1000, 3),
            'response_max_ms':round(ordered[-1] * 1000, 3), 'past_nominal_deadline':late_count,
            'elapsed_seconds':round(elapsed_seconds, 3)}


def exercise(executable: Path, folder: Path, secret: Path, port: int, host: Path,
             bundle: Path, output: Path, mode: str, payload: bytes, expected: bytes):
    if sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true' or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise RuntimeError('Only a disposable hosted Windows runner is supported')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    if any(not path.resolve(strict=True).is_relative_to(runner) for path in (executable, folder, secret, host, bundle)):
        raise RuntimeError('Unexpected test path')
    if not output.parent.resolve(strict=True).is_relative_to(runner) or output.exists() or output.is_symlink() or not mode.startswith('--realtime='):
        raise RuntimeError('Unexpected output or mode')
    chunks = blocks(payload)
    if len(chunks) not in (8, 469) or len(expected) != 12 + len(chunks) * (4 + 512 * 8):
        raise ValueError('Unexpected synthetic fixture')
    from newsrs.windows_process_job import WindowsProcessJob

    kernel = ctypes.WinDLL('kernel32', use_last_error=True, winmode=0x00000800)
    kernel.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    kernel.CreateNamedPipeW.restype = wintypes.HANDLE
    kernel.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]; kernel.ConnectNamedPipe.restype = wintypes.BOOL
    kernel.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel.WriteFile.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]; kernel.CloseHandle.restype = wintypes.BOOL
    name = r'\\.\pipe\newsrs-vst-test-' + uuid4().hex
    # Single local-only, non-inheritable server handle; only the probe opens
    # an inheritable read end for the confined host.
    pipe = kernel.CreateNamedPipeW(name, 0x00000002 | 0x00080000, 0x00000008, 1, 65536, 65536, 0, None)
    if pipe == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    connected = queue.Queue(maxsize=1)
    def connect():
        ok = bool(kernel.ConnectNamedPipe(pipe, None)); error = 0 if ok else ctypes.get_last_error()
        connected.put((ok or error == 535, error))  # ERROR_PIPE_CONNECTED
    worker = threading.Thread(target=connect, daemon=True); worker.start()
    launcher = "import subprocess,sys\nif sys.stdin.buffer.readline()!=b'start\\n': raise SystemExit(2)\np=subprocess.Popen(sys.argv[1:],stdin=subprocess.DEVNULL)\nraise SystemExit(p.wait())\n"
    child = None
    try:
        with WindowsProcessJob() as job:
            child = job.start_cooperative([sys.executable, '-I', '-u', '-c', launcher, str(executable), str(executable),
                str(folder), str(secret), str(port), str(host), str(bundle), str(output), mode, name],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, close_fds=True)
            try:
                ok, error = connected.get(timeout=20)
            except queue.Empty:
                raise RuntimeError('Synthetic input pipe did not connect') from None
            if not ok:
                raise OSError(error, 'Synthetic input pipe connection failed')
            def await_output(size):
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    if output.exists() and output.stat().st_size >= size:
                        return
                    if child.poll() is not None:
                        raise RuntimeError('Confined host exited before the next block')
                    time.sleep(.001)
                raise RuntimeError('Confined host did not produce the next block')
            def send(data):
                buffer = ctypes.create_string_buffer(data); written = wintypes.DWORD()
                if not kernel.WriteFile(pipe, buffer, len(data), ctypes.byref(written), None) or written.value != len(data):
                    raise OSError(ctypes.get_last_error(), 'Synthetic pipe write failed')
            await_output(12)
            period = 512 / 48000
            started = time.perf_counter(); response_times = []; late_count = 0
            for index, chunk in enumerate(chunks, 1):
                scheduled = started + (index - 1) * period
                delay = scheduled - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                sent_at = time.perf_counter()
                send(chunk)
                await_output(12 + index * (4 + 512 * 8))
                observed_at = time.perf_counter()
                response_times.append(observed_at - sent_at)
                late_count += int(observed_at > scheduled + period)
            timing = summarize_timing(response_times, late_count, time.perf_counter() - started)
            send(struct.pack('<I', 0))
            stdout, stderr = child.communicate(timeout=20)
            if child.returncode or json.loads(stdout) != {'appcontainer_file_network_negative_controls':True, 'profile_removed':True}:
                raise RuntimeError('Confined streaming probe failed: ' + stderr.decode(errors='replace')[-500:])
            if output.read_bytes() != expected:
                raise RuntimeError('Confined streamed audio differs from control')
    finally:
        kernel.CloseHandle(pipe)
        worker.join(timeout=2)
        if child is not None:
            for stream in (child.stdin, child.stdout, child.stderr):
                if stream is not None:
                    stream.close()
    return timing
