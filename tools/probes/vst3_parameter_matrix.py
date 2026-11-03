#!/usr/bin/env python3
"""Test specific known LSP classes with synthetic audio in isolated hosts."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import struct

from newsrs.vst3_process import IsolatedVst3Process, Vst3Error, scan_vst3_parameters


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


CASES = (
    ('Compressor Stereo', '647370206B31732020202020756E7363', 536350147, 'Input gain', .6),
    ('Graphic Equalizer x16 Stereo', '6473702067653136732020206172676C', 536350147, 'Input gain', .6),
    ('Parametric Equalizer x8 Stereo', '64737020706538732020202061356538', 536350147, 'Input gain', .6),
    ('Artistic Delay Stereo', '647370206B763136732020206B626272', 409613204, 'Output gain', .6),
    ('Slapback Delay Stereo', '6473702073643136732020203078786A', 409613204, 'Output gain', .6),
    ('Impulse Reverb Stereo', '64737020696E6831732020206F397A6A', 409613204, 'Output gain', .6),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-vst3-matrix', action='store_true')
    parser.add_argument('--host', type=Path, required=True); parser.add_argument('--host-sha256', required=True)
    parser.add_argument('--plugin', type=Path, required=True); parser.add_argument('--plugin-sha256', required=True)
    args = parser.parse_args()
    if not args.run_synthetic_vst3_matrix: parser.error('Explicit --run-synthetic-vst3-matrix is required.')
    host, plugin = args.host.resolve(strict=True), args.plugin.resolve(strict=True)
    binary = plugin / 'Contents/x86_64-linux' / (plugin.stem + '.so')
    if (not re.fullmatch('[0-9a-f]{64}', args.host_sha256) or not re.fullmatch('[0-9a-f]{64}', args.plugin_sha256)
            or digest(host) != args.host_sha256 or digest(binary) != args.plugin_sha256):
        parser.error('Test file hash mismatch.')
    blocks = []
    for block in range(200):
        values = (.7 * math.sin(2 * math.pi * (440 if i % 2 == 0 else 660) * (block * 512 + i // 2) / 48000) for i in range(1024))
        blocks.append(struct.pack('<1024f', *values))

    def process(class_id, parameters):
        result = hashlib.sha256()
        with IsolatedVst3Process(host, plugin, class_id, parameters=parameters) as instance:
            latency = instance.latency_frames
            for block in blocks: result.update(instance.process_block(block))
        return result.hexdigest(), latency

    rows = []
    for name, class_id, parameter_id, title, value in CASES:
        parameters = scan_vst3_parameters(host, plugin, class_id)
        selected = [entry for entry in parameters if entry['id'] == parameter_id and entry['title'] == title and entry['editable']]
        if len(selected) != 1: raise RuntimeError('Expected parameter is not available: ' + name)
        original, delay = process(class_id, [])
        adjusted, adjusted_delay = process(class_id, [{'id': parameter_id, 'value': value}])
        if adjusted == original: raise RuntimeError('Synthetic output did not change: ' + name)
        rows.append({'class': name, 'class_id': class_id, 'parameter_count': len(parameters),
                     'parameter_id': parameter_id, 'parameter_title': title, 'parameter_value': value,
                     'default_output_sha256': original, 'adjusted_output_sha256': adjusted,
                     'default_latency_samples': delay, 'adjusted_latency_samples': adjusted_delay})

    limiter = '64737020623173202020202072667563'
    try:
        process(limiter, [])
    except Vst3Error as error:
        if 'změnil hlášenou latenci' not in str(error): raise
    else:
        raise RuntimeError('Expected the test limiter latency change to be rejected.')
    if digest(host) != args.host_sha256 or digest(binary) != args.plugin_sha256:
        raise RuntimeError('Host or plugin changed during testing.')
    print(json.dumps({'ok': True, 'host_sha256': args.host_sha256, 'plugin_binary_sha256': args.plugin_sha256,
                      'sample_rate': 48000, 'channels': 2, 'synthetic_frames': 200 * 512,
                      'cases': rows, 'limiter_dynamic_latency_rejected': True,
                      'actual_audio_device_used': False, 'system_configuration_changed': False}, indent=2))


if __name__ == '__main__': main()
