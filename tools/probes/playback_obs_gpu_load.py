#!/usr/bin/env python3
"""Correlate isolated current UI playback with synthetic GPU and OBS work."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
NODE = ROOT / 'tools/probes/playback_load_browser.cjs'
LOAD = ROOT / 'tools/probes/obs_deb_yue_concurrency.py'

def stop(process):
    if process and process.poll() is None:
        process.terminate()
        try: process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill(); process.wait(timeout=10)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-load', action='store_true')
    parser.add_argument('--package', required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--engine-dir', required=True)
    parser.add_argument('--model-dir', required=True)
    parser.add_argument('--chromium', required=True)
    parser.add_argument('--node-path', required=True)
    args = parser.parse_args()
    if not args.run_isolated_load:
        parser.error('Explicit isolated GPU/OBS test is required')
    browser = load = None
    try:
        env = dict(os.environ, NODE_PATH=args.node_path)
        browser = subprocess.Popen(['node', str(NODE), '--run-disposable-browser', '--chromium', args.chromium],
            cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        ready = json.loads(browser.stdout.readline())
        if not ready.get('ready') or browser.poll() is not None:
            raise RuntimeError('Browser fixture did not start')
        load = subprocess.Popen([sys.executable, str(LOAD), '--run-synthetic-concurrency', '--package', args.package,
            '--expected-sha256', args.expected_sha256, '--engine-dir', args.engine_dir, '--model-dir', args.model_dir],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
        output, _ = load.communicate(timeout=180)
        if load.returncode: raise RuntimeError('GPU/OBS worker failed')
        result = json.loads(output)
        browser.stdin.write('stop\n'); browser.stdin.flush()
        remaining, _ = browser.communicate(timeout=20)
        if browser.returncode: raise RuntimeError('Browser failed')
        samples = json.loads(remaining)['samples']
        recording = result['obs']['obs_smoke']['integration']['audio_recording']
        start, end = recording['recording_active_initial_monotonic'], recording['recording_active_later_monotonic']
        overlap = [x for x in samples if start <= x['monotonic'] <= end]
        if len(overlap) < 2 or any(x['paused'] or x['ready'] < 3 for x in overlap):
            raise RuntimeError('Playback did not overlap the OBS recording reliably')
        intervals = []
        for a, b in zip(overlap, overlap[1:]):
            intervals.append({'elapsed': round(b['monotonic']-a['monotonic'], 3), 'audio':round(b['time']-a['time'], 3),
                              'spectrum':a['enabled'], 'renderer_task':round(b['task']-a['task'], 4),
                              'renderer_script':round(b['script']-a['script'], 4)})
        print(json.dumps({'ok': True, 'current_package': args.expected_sha256,
            'gpu_samples_during_recording':result['gpu_process_samples_in_recording'],
            'recording_window_seconds':round(end-start,3), 'browser_samples_in_recording':len(overlap),
            'playback_intervals':intervals, 'recorded_separate_tone_ok':recording['audio_ok'],
            'music_elapsed_seconds':result['music']['elapsed_seconds'], 'audio_output':'Chrome muted; OBS separate synthetic tone'}))
    finally:
        stop(load); stop(browser)

if __name__ == '__main__': main()
