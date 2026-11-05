#!/usr/bin/env python3
"""Run two disposable Flatpak probes: GPU generation and OBS playlist audio.

The instances use separate synthetic databases. OBS is software encoded and
never accesses a user profile, physical audio or an external streaming service.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from obs_flatpak_acestep_concurrency import own_gpu_memory, stop_music
from obs_deb_yue_concurrency import stop

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-concurrency', action='store_true')
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--bundle-sha256', required=True)
    parser.add_argument('--deb', type=Path, required=True)
    parser.add_argument('--deb-sha256', required=True)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--chromium', type=Path, required=True)
    parser.add_argument('--generated-audio', type=Path, required=True)
    parser.add_argument('--audio-sha256', required=True)
    args = parser.parse_args()
    if not args.run_synthetic_concurrency or not args.upstream.is_absolute() or not args.chromium.is_absolute():
        parser.error('Explicit test flag and absolute upstream and browser paths are required.')
    import pynvml
    pynvml.nvmlInit()
    music = obs = None
    try:
        gpu = pynvml.nvmlDeviceGetHandleByIndex(0)
        if pynvml.nvmlDeviceGetMemoryInfo(gpu).free < 6500 * 1024**2:
            raise RuntimeError('Not enough free GPU memory for this synthetic test.')
        with tempfile.TemporaryFile(mode='w+t') as music_output, tempfile.TemporaryFile(mode='w+t') as obs_output:
            try:
                obs = subprocess.Popen([sys.executable, str(ROOT/'tools/probes/flatpak_obs_hls_smoke.py'),
                    '--run-synthetic-recording', '--bundle', str(args.bundle), '--expected-sha256', args.bundle_sha256,
                    '--live-audio', '--generated-audio', str(args.generated_audio), '--expected-audio-sha256', args.audio_sha256,
                    '--full-track'], stdin=subprocess.DEVNULL, stdout=obs_output, close_fds=True)
                music = subprocess.Popen([sys.executable, str(ROOT/'tools/probes/flatpak_acestep_browser.py'),
                    '--run-synthetic-gpu', '--long-run', '--bundle', str(args.bundle), '--bundle-sha256', args.bundle_sha256,
                    '--deb', str(args.deb), '--deb-sha256', args.deb_sha256, '--upstream', str(args.upstream),
                    '--chromium', str(args.chromium)], stdin=subprocess.DEVNULL, stdout=music_output, close_fds=True)
                samples = []
                deadline = time.monotonic() + 300
                while time.monotonic() < deadline and (obs.poll() is None or music.poll() is None):
                    if music.poll() is None and obs.poll() is None:
                        memory = own_gpu_memory(pynvml, gpu, music.pid)
                        if memory: samples.append((time.monotonic(), memory))
                    time.sleep(.2)
                if music.poll() is None or obs.poll() is None: raise RuntimeError('Concurrent probe timed out.')
                if music.returncode or obs.returncode: raise RuntimeError('Music or isolated OBS probe failed.')
                music_output.seek(0); music_result = json.load(music_output)
                obs_output.seek(0); obs_result = json.load(obs_output)
                recording = obs_result['obs']['obs_smoke']['integration']
                if recording.get('time_namespace') != os.stat('/proc/self/ns/time').st_ino:
                    raise RuntimeError('OBS and the parent use different time namespaces.')
                overlap = [sample for sample in samples if recording['recording_start_monotonic'] <= sample[0] <= recording['recording_end_monotonic']]
                if (not music_result.get('ok') or not music_result.get('cuda_diffusion_marker_observed') or
                    not obs_result.get('ok') or not recording.get('audio_test_ok') or
                    not recording.get('generated_audio_similarity', {}).get('matched') or not overlap):
                    raise RuntimeError('Generated audio, GPU process or recording overlap was not confirmed: ' + json.dumps({
                        'music_ok': music_result.get('ok'), 'cuda_marker': music_result.get('cuda_diffusion_marker_observed'),
                        'obs_ok': obs_result.get('ok'), 'audio_ok': recording.get('audio_test_ok'),
                        'audio_similarity': recording.get('generated_audio_similarity'), 'overlap_samples': len(overlap),
                        'own_process_samples': len(samples), 'recording_start': recording.get('recording_start_monotonic'),
                        'recording_end': recording.get('recording_end_monotonic'),
                        'first_process_sample': samples[0][0] if samples else None,
                        'last_process_sample': samples[-1][0] if samples else None}))
                print(json.dumps({'ok': True, 'separate_synthetic_datasets': True, 'sample_interval_seconds': .2,
                    'gpu_memory_samples_during_confirmed_obs_recording': len(overlap),
                    'first_observed_offset_seconds': round(overlap[0][0] - recording['recording_start_monotonic'], 3),
                    'last_observed_offset_seconds': round(overlap[-1][0] - recording['recording_start_monotonic'], 3),
                    'max_own_model_gpu_bytes_sampled': max(sample[1] for sample in overlap),
                    'music': music_result, 'obs': obs_result}, indent=2))
            finally:
                stop(obs)
                stop_music(music)
    finally:
        pynvml.nvmlShutdown()


if __name__ == '__main__': main()
