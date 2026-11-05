"""Bounded, experimental Windows YuE2 process attempt; not an application worker.

Process jobs manage lifetime, not access to the network, devices or files.
Use only trusted engines and models. No output is validated or published here.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

from newsrs.windows_yue_inputs import verified_inputs
from newsrs.yue_worker import YueRequest


class ProcessError(Exception):
    pass


_LAUNCHER = r'''
import subprocess, sys
if sys.stdin.buffer.readline(7) != b'start\n': raise SystemExit(2)
raise SystemExit(subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                close_fds=True))
'''


def run_attempt(expected, request: YueRequest, work: Path, *, device='CPU', timeout_seconds=600):
    """Run one attempt in an existing empty private directory, retaining its files.

    The result is only the process exit code and timeout status. An exit code
    of zero is not proof of a valid WAV or a completed/published queue job.
    """
    if sys.platform != 'win32':
        raise ProcessError('Windows proces je dostupný pouze ve Windows.')
    if (not isinstance(request, YueRequest) or device not in ('CPU', 'Vulkan0', 'CUDA0')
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
            child = None; timed_out = False
            with WindowsProcessJob() as job:
                try:
                    child = job.start_cooperative([sys.executable, '-I', '-c', _LAUNCHER, *command],
                        cwd=str(work), env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
                    try: exit_code = child.wait(timeout=timeout_seconds)
                    except subprocess.TimeoutExpired:
                        timed_out = True; exit_code = None
                finally:
                    job.close()
                    if child is not None:
                        if child.poll() is None: child.wait(timeout=10)
                        if child.stdin is not None: child.stdin.close()
            return {'exit_code':exit_code, 'timed_out':timed_out}
