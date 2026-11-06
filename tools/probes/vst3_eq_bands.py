#!/usr/bin/env python3
"""Measure two known equalizer bands using disposable synthetic stereo audio."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import struct

from newsrs.vst3_process import IsolatedVst3Process, scan_vst3_parameters

CLASS = '6473702067653136732020206172676C'
BANDS = ((1000, 499396182, 'Band gain 1K'), (10000, 267375445, 'Band gain 10K'))
RATE, FRAMES, BLOCKS = 48000, 512, 100


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-eq-test', action='store_true')
    parser.add_argument('--host', type=Path, required=True); parser.add_argument('--host-sha256', required=True)
    parser.add_argument('--plugin', type=Path, required=True); parser.add_argument('--plugin-sha256', required=True)
    args = parser.parse_args()
    if not args.run_synthetic_eq_test: parser.error('Explicit --run-synthetic-eq-test is required.')
    host, plugin = args.host.resolve(strict=True), args.plugin.resolve(strict=True)
    binary = plugin / 'Contents/x86_64-linux' / (plugin.stem + '.so')
    if (not re.fullmatch('[0-9a-f]{64}', args.host_sha256) or not re.fullmatch('[0-9a-f]{64}', args.plugin_sha256)
            or digest(host) != args.host_sha256 or digest(binary) != args.plugin_sha256):
        parser.error('Test file hash mismatch.')
    parameters = scan_vst3_parameters(host, plugin, CLASS)
    for _, parameter_id, title in BANDS:
        if len([p for p in parameters if p['id'] == parameter_id and p['title'] == title and p['editable']]) != 1:
            raise RuntimeError('Expected equalizer band is unavailable: ' + title)

    def process(settings):
        output = []
        with IsolatedVst3Process(host, plugin, CLASS, parameters=settings) as instance:
            latency = instance.latency_frames
            for block in range(BLOCKS):
                values = []
                for i in range(FRAMES):
                    t = (block * FRAMES + i) / RATE
                    sample = .01 * sum(math.sin(2 * math.pi * frequency * t) for frequency, _, _ in BANDS)
                    values.extend((sample, sample))
                output.extend(struct.unpack('<1024f', instance.process_block(struct.pack('<1024f', *values))))
        if any(not math.isfinite(value) for value in output) or max(map(abs, output)) >= .95:
            raise RuntimeError('Output is non-finite or near clipping.')
        return output[9600:], latency

    def amplitude(samples, frequency, channel):
        samples = samples[channel::2]
        real = sum(value * math.cos(2 * math.pi * frequency * i / RATE) for i, value in enumerate(samples))
        imag = sum(value * math.sin(2 * math.pi * frequency * i / RATE) for i, value in enumerate(samples))
        return math.hypot(real, imag) * 2 / len(samples)

    baseline, latency = process([])
    rows = []
    for selected_frequency, parameter_id, title in BANDS:
        modified, modified_latency = process([{'id': parameter_id, 'value': .8}])
        if modified_latency != latency: raise RuntimeError('Reported latency changed.')
        ratios = {}
        for frequency, _, _ in BANDS:
            ratios[str(frequency)] = []
            for channel in (0, 1):
                original = amplitude(baseline, frequency, channel)
                if original < .005: raise RuntimeError('Reference tone is missing.')
                ratio = amplitude(modified, frequency, channel) / original
                if not (ratio > 2 if frequency == selected_frequency else .75 < ratio < 1.25):
                    raise RuntimeError('Unexpected frequency response.')
                ratios[str(frequency)].append(round(ratio, 4))
        rows.append({'parameter_id': parameter_id, 'title': title, 'normalized_value': .8, 'amplitude_ratios_left_right': ratios})
    if digest(host) != args.host_sha256 or digest(binary) != args.plugin_sha256:
        raise RuntimeError('Host or plugin changed during testing.')
    print(json.dumps({'ok': True, 'host_sha256': args.host_sha256, 'plugin_binary_sha256': args.plugin_sha256,
                      'class_id': CLASS, 'sample_rate': RATE, 'stereo_frames_per_run': FRAMES * BLOCKS,
                      'discarded_initial_frames': 4800, 'reported_latency_samples': latency, 'bands': rows,
                      'physical_audio_used': False, 'obs_used': False}, indent=2))


if __name__ == '__main__': main()
