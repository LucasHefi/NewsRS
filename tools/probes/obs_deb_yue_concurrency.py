#!/usr/bin/env python3
"""Opt-in synthetic OBS recording alongside the extracted DEB GPU worker.

The OBS launcher performs its isolation checks independently and records only
synthetic data in a disposable profile. This wrapper also runs its negative
control before launching any OBS process. No streaming is started.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / 'tools/probes/obs_runtime_isolation.py'
MUSIC = ROOT / 'tools/probes/deb_yue2_smoke.py'


def processes():
    """Observe names and parents only; command lines are read for our child."""
    result = {}
    for path in Path('/proc').iterdir():
        if not path.name.isdigit():
            continue
        try:
            stat = (path / 'stat').read_text()
            end = stat.rfind(')')
            name = stat[stat.find('(') + 1:end]
            parent = int(stat[end + 2:].split()[1])
            result[int(path.name)] = (parent, name)
        except (OSError, ValueError, IndexError):
            continue
    return result


def is_descendant(pid, ancestor, table):
    visited = set()
    while pid in table and pid not in visited:
        if pid == ancestor:
            return True
        visited.add(pid)
        pid = table[pid][0]
    return False


def gpu_child(root_pid):
    table = processes()
    for pid, (_, name) in table.items():
        if name == 'yue-synth' and is_descendant(pid, root_pid, table):
            try:
                arguments = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
            except OSError:
                continue
            if b'--device' in arguments and b'Vulkan0' in arguments:
                return pid
    return None


def stop(process):
    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-concurrency', action='store_true')
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--engine-dir', type=Path, required=True)
    parser.add_argument('--model-dir', type=Path, required=True)
    args = parser.parse_args()
    if not args.run_synthetic_concurrency:
        parser.error('Explicit synthetic OBS recording and GPU consent is required.')
    control = subprocess.run([sys.executable, str(OBS), '--negative-control'], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, text=True, timeout=30, check=True)
    if json.loads(control.stdout).get('negative_control_pass') is not True:
        raise RuntimeError('Isolation negative control failed; no OBS was started.')
    music = obs = None
    samples = []
    with tempfile.TemporaryFile(mode='w+t') as music_output, tempfile.TemporaryFile(mode='w+t') as obs_output:
        try:
            music = subprocess.Popen([sys.executable, str(MUSIC), '--run-synthetic-gpu', '--long-run',
                '--package', str(args.package), '--expected-sha256', args.expected_sha256,
                '--engine-dir', str(args.engine_dir), '--model-dir', str(args.model_dir)],
                stdin=subprocess.DEVNULL, stdout=music_output, close_fds=True)
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and music.poll() is None:
                pid = gpu_child(music.pid)
                if pid is not None:
                    samples.append(time.monotonic())
                    break
                time.sleep(.1)
            if not samples:
                raise RuntimeError('The isolated Vulkan engine did not start.')
            obs = subprocess.Popen([sys.executable, str(OBS), '--obs-audio'], stdin=subprocess.DEVNULL,
                                   stdout=obs_output, close_fds=True)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline and (music.poll() is None or obs.poll() is None):
                if music.poll() is None and gpu_child(music.pid) is not None:
                    samples.append(time.monotonic())
                time.sleep(.2)
            if music.poll() is None or obs.poll() is None:
                raise RuntimeError('The concurrent test timed out.')
            if music.returncode or obs.returncode:
                raise RuntimeError('The worker or the isolated OBS test failed.')
            music_output.seek(0); music_result = json.load(music_output)
            obs_output.seek(0); obs_result = json.load(obs_output)
            audio = obs_result['obs_smoke']['integration']['audio_recording']
            start, end = audio['recording_active_initial_monotonic'], audio['recording_active_later_monotonic']
            concurrent = [sample for sample in samples if start <= sample <= end]
            if (not music_result['ok'] or not obs_result['pass'] or not audio['audio_ok']
                    or not audio['recording_active_initial'] or not audio['recording_active_later'] or not concurrent):
                raise RuntimeError('Recording, audio, GPU child or overlap was not confirmed.')
            print(json.dumps({'ok': True, 'negative_control_pass': True, 'gpu_process_samples_in_recording':len(concurrent),
                  'sample_interval_seconds':.2, 'first_observed_offset_seconds':round(concurrent[0] - start, 3),
                  'last_observed_offset_seconds':round(concurrent[-1] - start, 3),
                  'recording_observation_seconds':round(end - start, 3), 'music':music_result, 'obs':obs_result}))
            return 0
        finally:
            stop(obs); stop(music)


if __name__ == '__main__':
    sys.exit(main())
