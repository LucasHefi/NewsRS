#!/usr/bin/env python3
"""Correlate synthetic GPU generation with recorded packaged web playback."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from obs_deb_yue_concurrency import gpu_child, stop

ROOT = Path(__file__).resolve().parents[2]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-concurrency', action='store_true')
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--engine-dir', type=Path, required=True)
    parser.add_argument('--model-dir', type=Path, required=True)
    parser.add_argument('--ffmpeg', type=Path, required=True)
    parser.add_argument('--baseline-ui', action='store_true', help='Expect an extracted desktop tree with the old web UI')
    parser.add_argument('--sample-ms', type=int, default=3000)
    args = parser.parse_args()
    if not args.run_isolated_concurrency: parser.error('Explicit isolated concurrency test required')
    if not 3000 <= args.sample_ms <= 10000: parser.error('Sample duration must be 3000–10000 ms')
    music = obs = None
    samples=[]
    with tempfile.TemporaryFile(mode='w+t') as music_out, tempfile.TemporaryFile(mode='w+t') as obs_out:
        try:
            music=subprocess.Popen([sys.executable,str(ROOT/'tools/probes/deb_yue2_smoke.py'),
                '--run-synthetic-gpu','--long-run','--package-kind','desktop','--package',str(args.package),
                '--expected-sha256',args.expected_sha256,'--engine-dir',str(args.engine_dir),'--model-dir',str(args.model_dir)],
                stdin=subprocess.DEVNULL,stdout=music_out)
            deadline=time.monotonic()+120
            while time.monotonic()<deadline and music.poll() is None:
                if gpu_child(music.pid) is not None: samples.append(time.monotonic());break
                time.sleep(.1)
            if not samples: raise RuntimeError('Synthetic Vulkan worker did not start')
            obs=subprocess.Popen([sys.executable,str(ROOT/'tools/probes/obs_desktop_audio_isolated.py'),
                '--run-disposable-obs','--web-player','--sample-ms',str(args.sample_ms),'--package-root',str(args.package_root),'--ffmpeg',str(args.ffmpeg)],
                stdin=subprocess.DEVNULL,stdout=obs_out)
            deadline=time.monotonic()+180
            while time.monotonic()<deadline and (obs.poll() is None or music.poll() is None):
                if music.poll() is None and gpu_child(music.pid) is not None: samples.append(time.monotonic())
                time.sleep(.2)
            if music.poll() is None or obs.poll() is None: raise RuntimeError('Concurrent test timed out')
            if music.returncode or obs.returncode: raise RuntimeError('GPU generation or OBS/player probe failed')
            music_out.seek(0); music_result=json.load(music_out)
            obs_out.seek(0); obs_result=json.load(obs_out)
            browser=obs_result['browser'];start,end=obs_result['recording_start'],obs_result['recording_end']
            if not (start <= browser['started'] < browser['middle'] < browser['ended'] <= end):
                raise RuntimeError('Browser samples do not overlap the OBS recording')
            before=[t for t in samples if browser['started'] <= t <= browser['middle']]
            after=[t for t in samples if browser['middle'] <= t <= browser['ended']]
            if not before or not after or browser['baseline'] != args.baseline_ui or (not args.baseline_ui and not browser['spectrum_signal']) or not music_result['ok']:
                raise RuntimeError('GPU, spectrum or sampled overlap was not confirmed')
            print(json.dumps({'ok':True,'package_sha256':args.expected_sha256,
                'obs_version':obs_result['obs_version'],'audio_clock_advance':round(browser['audio_after']-browser['audio_before'],3),
                'without_spectrum_seconds':round(browser['middle']-browser['started'],3),
                'with_spectrum_seconds':round(browser['ended']-browser['middle'],3),
                'renderer_task_without':round(browser['task_without'],3),'renderer_task_with':round(browser['task_with'],3),
                'frames_without':browser['frames_without'],'frames_with':browser['frames_with'],
                'baseline_ui':browser['baseline'],'focus_preserved':browser['focus_preserved'],
                'rendered_queue_rows':browser['rendered_queue_rows'],'queue_move_ms':round(browser['queue_move_ms'],1),
                'gpu_samples_without':len(before),'gpu_samples_with':len(after),
                'recorded_tone_windows':obs_result['tone_windows'],'recorded_audio_seconds':obs_result['decoded_seconds'],
                'silent_interior_100ms_windows':obs_result['silent_interior_100ms_windows'],
                'spectrum_signal':browser['spectrum_signal'],'music_elapsed_seconds':music_result['elapsed_seconds'],
                'source':obs_result['source'],'physical_audio_devices':False,'streaming':False}))
        finally:
            stop(obs);stop(music)

if __name__ == '__main__': main()
