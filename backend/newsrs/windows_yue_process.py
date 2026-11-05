"""Bounded, experimental Windows YuE2 process attempt; not an application worker.

Process jobs manage lifetime, not access to the network, devices or files.
Use only trusted engines and models. No output is validated or published here.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from contextlib import contextmanager
from threading import Lock, Thread

from newsrs.windows_yue_inputs import verified_inputs
from newsrs.yue_worker import YueRequest


class ProcessError(Exception):
    pass


class ProcessExitUnconfirmed(ProcessError):
    """The owned process tree could not be confirmed stopped."""


_LAUNCHER = r'''
import subprocess, sys
if sys.stdin.buffer.readline(7) != b'start\n': raise SystemExit(2)
handle = int(sys.argv[1]); startup = None
if handle:
    startup = subprocess.STARTUPINFO()
    startup.lpAttributeList = {'handle_list': [handle]}
raise SystemExit(subprocess.call(sys.argv[2:], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=sys.stderr,
                                close_fds=True, startupinfo=startup))
'''


class NarProgress:
    """Extract bounded complete NAR markers; never retain other log content."""
    def __init__(self, expected_steps):
        if type(expected_steps) is not int or not 1 <= expected_steps <= 64:
            raise ValueError('Invalid step count')
        self.expected = expected_steps; self.pending = b''; self.discard = False
        self.highest = 0; self.lock = Lock()

    def feed(self, chunk):
        parts = chunk.split(b'\n')
        for index, part in enumerate(parts):
            if not self.discard:
                if len(self.pending) + len(part) > 1024:
                    self.pending = b''; self.discard = True
                else:
                    self.pending += part
            if index < len(parts) - 1:
                if not self.discard:
                    match = re.match(rb'^\[NAR\] Step ([1-9][0-9]?)/([1-9][0-9]?),', self.pending)
                    if match:
                        step, total = map(int, match.groups())
                        if total == self.expected and step <= total:
                            with self.lock: self.highest = max(self.highest, step)
                self.pending = b''; self.discard = False

    def value(self):
        with self.lock: return self.highest


@contextmanager
def _inheritable_copy(handle):
    """Duplicate only the worker lock for explicit child inheritance."""
    if handle is None:
        yield None; return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32.dll', use_last_error=True, winmode=0x00000800)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.DuplicateHandle.argtypes = [wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                       ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.DuplicateHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]; kernel.CloseHandle.restype = wintypes.BOOL
    process = kernel.GetCurrentProcess(); duplicate = wintypes.HANDLE()
    if not kernel.DuplicateHandle(process, handle, process, ctypes.byref(duplicate), 0, True, 2):
        raise ctypes.WinError(ctypes.get_last_error())
    try: yield duplicate.value
    finally: kernel.CloseHandle(duplicate)


def run_attempt(expected, request: YueRequest, work: Path, *, device='CPU', timeout_seconds=600, check=None, lock_handle=None, progress=None):
    """Run one attempt in an existing empty private directory, retaining its files.

    The result is only the process exit code and timeout status. An exit code
    of zero is not proof of a valid WAV or a completed/published queue job.
    """
    if sys.platform != 'win32':
        raise ProcessError('Windows proces je dostupný pouze ve Windows.')
    if (not isinstance(request, YueRequest) or (check is not None and not callable(check))
            or (progress is not None and not callable(progress)) or device not in ('CPU', 'Vulkan0', 'CUDA0')
            or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 1800):
        raise ProcessError('Neplatné nastavení hudebního procesu.')
    work = Path(work)
    if not work.is_absolute() or '..' in work.parts:
        raise ProcessError('Neplatná pracovní složka.')
    from newsrs.windows_files import (create_new_regular_file, hold_directory_tree,
                                      require_private_directory_acl)
    from newsrs.windows_metrics import system_directory
    from newsrs.windows_process_job import WindowsProcessJob
    system = system_directory()
    if system is None:
        raise ProcessError('Systémová složka Windows není dostupná.')
    with hold_directory_tree(Path(work.anchor), work):
        require_private_directory_acl(work)
        if any(work.iterdir()):
            raise ProcessError('Pracovní složka není prázdná.')
        with verified_inputs(expected) as (paths, _descriptors):
            if check is not None: check()
            payload = {'style':request.style, 'lyrics':request.lyrics, 'cot':'off',
                       'duration':request.duration_seconds, 'lm_seed':request.seed, 'seed':request.seed,
                       'steps':request.steps, 'output_format':'wav16'}
            if request.prevent_early_end:
                payload['semantic_sampling'] = {'min_tokens':request.duration_seconds * 25}
            fd = create_new_regular_file(work / 'request.json')
            with os.fdopen(fd, 'wb') as target:
                target.write(json.dumps(payload, ensure_ascii=False).encode('utf-8'))
                target.flush(); os.fsync(target.fileno())
            command = [str(paths['engine']), '--model', str(paths['model']), '--vae', str(paths['vae']),
                       '--request', str(work / 'request.json'), '--out', str(work / 'song.wav'),
                       '--max-seq', str(request.max_sequence), '--device', device,
                       '--duration', str(request.duration_seconds), '--lm-seed', str(request.seed),
                       '--seed', str(request.seed), '--steps', str(request.steps)]
            environment = {'SystemRoot':str(system.parent), 'PATH':str(system),
                           'TEMP':str(work), 'TMP':str(work)}
            child = None; reader = None; timed_out = False; parser = NarProgress(request.steps)
            with WindowsProcessJob() as job:
                try:
                    with _inheritable_copy(lock_handle) as inherited:
                        startup = None
                        if inherited is not None:
                            startup = subprocess.STARTUPINFO()
                            startup.lpAttributeList = {'handle_list': [inherited]}
                        child = job.start_cooperative([sys.executable, '-I', '-c', _LAUNCHER, str(inherited or 0), *command],
                            cwd=str(work), env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=startup)
                    def read_progress():
                        try:
                            while block := os.read(child.stderr.fileno(), 4096): parser.feed(block)
                        except (OSError, ValueError): pass
                    reader = Thread(target=read_progress, name='newsrs-windows-yue-progress', daemon=True)
                    reader.start()
                    import time
                    deadline = time.monotonic() + timeout_seconds
                    reported = 0
                    while True:
                        if check is not None: check()
                        value = parser.value()
                        if value > reported and progress is not None:
                            progress(value); reported = value
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            timed_out = True; exit_code = None; break
                        try:
                            exit_code = child.wait(timeout=min(.5, remaining)); break
                        except subprocess.TimeoutExpired:
                            pass
                finally:
                    try:
                        job.close()
                        if child is not None and child.poll() is None: child.wait(timeout=10)
                    except (OSError, subprocess.SubprocessError):
                        raise ProcessExitUnconfirmed('Ukončení hudebního procesu nelze potvrdit.') from None
                    finally:
                        if child is not None and child.stdin is not None: child.stdin.close()
                        if reader is not None:
                            reader.join(timeout=5)
                            if not reader.is_alive(): child.stderr.close()
            if progress is not None and parser.value() > reported: progress(parser.value())
            return {'exit_code':exit_code, 'timed_out':timed_out}
