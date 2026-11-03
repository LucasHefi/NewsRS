"""Exercise process identity checks used by the opt-in GPU measurement."""
import subprocess
import sys
import os
import signal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools' / 'probes'))
from acestep_obs_concurrency import measured_overlap, owned_python, process_start
from obs_deb_yue_concurrency import processes


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='/proc process identity is Linux-specific')
def test_only_owned_probe_python_is_accepted():
    processes_started = []
    try:
        for argument in ('/probe.py', '/other.py'):
            processes_started.append(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)', argument],
                                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        table = processes()
        own, other = processes_started
        assert owned_python(own.pid, own.pid, table)
        assert not owned_python(other.pid, other.pid, table)
        assert not owned_python(own.pid, other.pid, table)
        assert isinstance(process_start(own.pid), int)
        old_start = process_start(own.pid)
        assert process_start(own.pid) == old_start
        own.terminate(); own.wait(timeout=5)
        assert process_start(own.pid) is None
    finally:
        for process in processes_started:
            if process.poll() is None:
                process.terminate(); process.wait(timeout=5)


def test_overlap_requires_both_processes_in_same_sample_and_a_completed_measured_run():
    runs = [{'run': 0, 'start_monotonic': 8, 'end_monotonic': 9},
            {'run': 1, 'start_monotonic': 10, 'end_monotonic': 11}]
    def sample(time, encoder, memory):
        return {'time': time, 'encoder': encoder, 'ace_gpu_bytes': memory, 'codecs': [0] if encoder else []}
    observations = [sample(8.5, True, 200), sample(10.2, True, None), sample(10.3, False, 200),
                    sample(10.5, True, 200), sample(11.5, True, 200), sample(12.5, True, 200)]
    assert measured_overlap(observations, runs, 9, 12) == [
        {'time': 10.5, 'run': 1, 'ace_gpu_bytes': 200, 'codecs': [0]}]


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='The probe uses Linux process groups')
def test_termination_runs_cleanup_of_own_child():
    code = '''import subprocess,sys,time
from acestep_obs_concurrency import stop,termination_guard
with termination_guard():
 child=subprocess.Popen([sys.executable,"-c","import time; time.sleep(30)"],start_new_session=True)
 try:
  print(child.pid,flush=True)
  time.sleep(30)
 finally: stop(child)
'''
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[2] / 'tools' / 'probes')
    parent = subprocess.Popen([sys.executable, '-c', code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    child_pid = None
    try:
        child_pid = int(parent.stdout.readline())
        parent.send_signal(signal.SIGTERM)
        parent.communicate(timeout=10)
        assert parent.returncode == 143
        assert process_start(child_pid) is None
    finally:
        if parent.poll() is None: parent.kill(); parent.wait(timeout=5)
        if child_pid is not None and process_start(child_pid) is not None:
            try: os.killpg(child_pid, signal.SIGKILL)
            except ProcessLookupError: pass
