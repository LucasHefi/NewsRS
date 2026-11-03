#!/usr/bin/env python3
"""Opt-in synthetic OBS recording alongside the packaged Flatpak GPU workflow.

OBS is launched exclusively by the independent, guarded isolation probe.
Its negative control must pass first; the probe records only synthetic media
in a disposable profile and does not start streaming or use sound devices.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from obs_deb_yue_concurrency import gpu_child, stop


ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / 'tools/probes/obs_runtime_isolation.py'
MUSIC = ROOT / 'tools/probes/flatpak_bundle_gpu.py'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-concurrency', action='store_true')
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--bundle-sha256', required=True)
    parser.add_argument('--deb', type=Path, required=True)
    parser.add_argument('--deb-sha256', required=True)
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
                '--bundle', str(args.bundle), '--bundle-sha256', args.bundle_sha256,
                '--deb', str(args.deb), '--deb-sha256', args.deb_sha256],
                stdin=subprocess.DEVNULL, stdout=music_output, close_fds=True)
            deadline = time.monotonic() + 150
            while time.monotonic() < deadline and music.poll() is None:
                if gpu_child(music.pid) is not None:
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
                raise RuntimeError('The worker or isolated OBS test failed.')
            music_output.seek(0)
            music_result = json.load(music_output)
            obs_output.seek(0)
            obs_result = json.load(obs_output)
            audio = obs_result['obs_smoke']['integration']['audio_recording']
            start, end = audio['recording_active_initial_monotonic'], audio['recording_active_later_monotonic']
            concurrent = [sample for sample in samples if start <= sample <= end]
            if (not music_result['ok'] or not music_result['flatpak_queued'] or not music_result['host_worker_separate']
                    or not obs_result['pass'] or not audio['audio_ok']
                    or not audio['recording_active_initial'] or not audio['recording_active_later'] or not concurrent):
                raise RuntimeError('Recording, audio, GPU child or overlap was not confirmed.')
            print(json.dumps({'ok': True, 'negative_control_pass': True,
                  'gpu_process_samples_in_recording': len(concurrent), 'sample_interval_seconds': .2,
                  'first_observed_offset_seconds': round(concurrent[0] - start, 3),
                  'last_observed_offset_seconds': round(concurrent[-1] - start, 3),
                  'recording_observation_seconds': round(end - start, 3),
                  'music': music_result, 'obs': obs_result}, indent=2))
            return 0
        finally:
            stop(obs)
            if music and music.poll() is None:
                music.terminate()
                try:
                    music.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    music.kill()
                    music.wait(timeout=10)


if __name__ == '__main__':
    sys.exit(main())
