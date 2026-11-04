#!/usr/bin/env python3
"""Compare pinned YuE2 default and minimum-frame sampling with synthetic lyrics.

Runs two actual GPU tasks in isolated worker sandboxes. The second changes only
semantic_sampling.min_tokens; it does not modify NewsRS application behavior.
An existing output folder is never replaced.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
from dataclasses import replace
import re
import sys
import time
import wave

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from newsrs.model_catalog import FILES
from newsrs.music_runtime import LOCAL_HASHES
from newsrs import yue_worker

LYRICS = '[verse]\nTohle je zkušební písnička.\nDnes si jenom zpíváme.\n'
STYLE = 'Czech language, melodic pop'

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        while chunk := f.read(1024 * 1024): h.update(chunk)
    return h.hexdigest()

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-synthetic-gpu', action='store_true')
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    if not args.run_synthetic_gpu: p.error('Pass --run-synthetic-gpu to run two GPU tasks.')
    target = args.output.absolute()
    if not target.parent.is_dir() or target.exists() or target.is_symlink():
        p.error('Output must be a new folder under an existing directory.')
    studio = Path.home() / '.local/share/localhost-recording-studio'
    runtime = yue_worker.YueRuntime(studio / 'engines/yue2.cpp/build', studio / 'models/yue2-3b/gguf' / FILES[0].name,
                                   studio / 'models/yue2-3b/gguf' / FILES[1].name, LOCAL_HASHES.copy())
    request = yue_worker.YueRequest(LYRICS, STYLE, 45, 42, 8)
    target.mkdir(mode=0o700)
    results = []
    with yue_worker.verified_files(runtime) as files:
        for mode in ('default', 'minimum_1125'):
            work = target / mode; work.mkdir(mode=0o700)
            started = time.monotonic(); running = None
            try:
                running = yue_worker.start_verified(files, replace(request, prevent_early_end=mode == 'minimum_1125'), work)
                status = running.wait(600)
            finally:
                if running and running.process.poll() is None: running.stop()
            if status != 0: raise RuntimeError(f'{mode} failed with status {status}')
            wav = work / 'song.wav'
            fd = os.open(wav, os.O_RDONLY | os.O_NOFOLLOW)
            try: shape = yue_worker.inspect_wav_fd(fd)
            finally: os.close(fd)
            log = (work / 'worker.log').read_text(errors='replace')
            semantic = re.findall(r'\[AR\] Semantic song 0: (?:end token at step \d+|\d+ tokens(?: \(truncated\))?)', log)
            budget = re.findall(r'\[AR\] Frame budget clamped to \d+ by the requested duration \([^\n]+\)', log)
            if not semantic or not budget: raise RuntimeError(f'{mode} missing expected engine diagnostics')
            results.append({'mode': mode, 'seconds': round(shape['frames'] / shape['sample_rate'], 6),
                            'frames': shape['frames'], 'sample_rate': shape['sample_rate'],
                            'channels': shape['channels'], 'sha256': digest(wav),
                            'elapsed_seconds': round(time.monotonic() - started, 2),
                            'semantic_diagnostics': semantic, 'duration_budget': budget})
    evidence = {'ok':True, 'model':'YuE2-3B Q8_0', 'engine_sha256':LOCAL_HASHES['yue-synth'],
                'model_sha256':FILES[0].sha256, 'vae_sha256':FILES[1].sha256,
                'requested_seconds':45, 'steps':8, 'seed':42, 'synthetic_input':True,
                'request_difference':'semantic_sampling.min_tokens=1125 in second case only',
                'results':results, 'quality_or_intelligibility_assessed':False,
                'obs_stream_windows_or_production_tested':False}
    (target / 'result.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(evidence, ensure_ascii=False, indent=2))

if __name__ == '__main__': main()
