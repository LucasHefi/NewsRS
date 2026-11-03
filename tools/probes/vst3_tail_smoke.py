#!/usr/bin/env python3
"""Verify a chosen VST3 effect tail using synthetic audio and Linux isolation."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import tempfile
import wave

from newsrs.vst3_render import render_wav
from newsrs.vst3_parameters import normalize_parameters


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-synthetic-tail', action='store_true')
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--host-sha256', required=True)
    parser.add_argument('--plugin', type=Path, required=True)
    parser.add_argument('--plugin-sha256', required=True)
    parser.add_argument('--class-id', required=True)
    parser.add_argument('--parameter', action='append', default=[], metavar='ID=VALUE')
    args = parser.parse_args()
    if not args.run_synthetic_tail:
        parser.error('Explicit --run-synthetic-tail is required.')
    host, plugin = args.host.resolve(strict=True), args.plugin.resolve(strict=True)
    binary = plugin / 'Contents/x86_64-linux' / (plugin.stem + '.so')
    if (not re.fullmatch('[0-9a-f]{64}', args.host_sha256)
            or not re.fullmatch('[0-9a-f]{64}', args.plugin_sha256)
            or digest(host) != args.host_sha256 or digest(binary) != args.plugin_sha256):
        parser.error('Host or effect hash mismatch.')
    try:
        changes = []
        for item in args.parameter:
            identifier, value = item.split('=', 1)
            changes.append({'id': int(identifier), 'value': float(value)})
        changes = normalize_parameters(changes)
    except (ValueError, TypeError):
        parser.error('Invalid VST3 parameter.')
    frames = 48000
    samples = [round(12000 * math.sin(2 * math.pi * (440 if channel == 0 else 660) * frame / 48000))
               if frame >= 38400 else 0 for frame in range(frames) for channel in range(2)]
    with tempfile.TemporaryDirectory(prefix='newsrs-vst3-tail-') as directory:
        source, baseline, extended = (Path(directory) / name for name in ('source.wav', 'baseline.wav', 'extended.wav'))
        with wave.open(str(source), 'wb') as output:
            output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000)
            output.writeframes(struct.pack('<' + 'h' * len(samples), *samples))
        baseline_result = render_wav(source, baseline, host=host, plugin=plugin, class_id=args.class_id, parameters=changes)
        extended_result = render_wav(source, extended, host=host, plugin=plugin, class_id=args.class_id, parameters=changes, tail_seconds=2)
        with wave.open(str(baseline), 'rb') as reader:
            baseline_frames = reader.getnframes()
            baseline_pcm = reader.readframes(baseline_frames)
        with wave.open(str(extended), 'rb') as reader:
            extended_frames = reader.getnframes()
            prefix = reader.readframes(baseline_frames)
            tail = reader.readframes(extended_frames - baseline_frames)
        if baseline_frames != frames or extended_frames != frames + 2 * 48000 or prefix != baseline_pcm:
            raise RuntimeError('Unexpected duration or changed output before the original end.')
        channels = list(struct.iter_unpack('<hh', tail))
        rms = [math.sqrt(sum(frame[channel] ** 2 for frame in channels) / len(channels)) / 32768 for channel in (0, 1)]
        if not all(value > 0.0001 for value in rms):
            raise RuntimeError(f'The selected effect did not produce a measurable stereo tail: {rms}')
        if digest(host) != args.host_sha256 or digest(binary) != args.plugin_sha256:
            raise RuntimeError('Host or effect changed during testing.')
        print(json.dumps({'ok': True, 'host_sha256': args.host_sha256, 'plugin_binary_sha256': args.plugin_sha256,
                          'class_id': args.class_id.upper(), 'parameters': changes, 'sample_rate': 48000, 'channels': 2,
                          'input_frames': frames, 'baseline_frames': baseline_frames, 'extended_frames': extended_frames,
                          'tail_seconds': 2, 'tail_rms': rms, 'prefix_matches': True,
                          'baseline_latency_samples': baseline_result['latency_samples'],
                          'extended_latency_samples': extended_result['latency_samples'],
                          'actual_audio_device_used': False, 'system_configuration_changed': False}, indent=2))


if __name__ == '__main__':
    main()
