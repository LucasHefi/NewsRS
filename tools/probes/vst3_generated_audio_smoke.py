#!/usr/bin/env python3
"""Opt-in offline VST3 check using a previously generated local WAV.

Only a pinned file under this project's data/spikes is read. All output is
temporary; no audio device, OBS, user library or streaming service is used.
"""
import argparse
from array import array
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import wave

from newsrs.vst3_process import isolation_negative_control
from newsrs.vst3_render import render_wav

ROOT = Path(__file__).resolve().parents[2]
CLASS_ID = '647370206B31732020202020756E7363'  # LSP Compressor Stereo


def checked_file(path, expected):
    if not re.fullmatch(r'[0-9a-f]{64}', expected) or path.is_symlink():
        raise ValueError('Invalid file or expected hash')
    path = path.resolve(strict=True)
    if not path.is_file():
        raise ValueError('Expected a regular file')
    with path.open('rb') as stream:
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
    if actual != expected:
        raise ValueError('File hash mismatch')
    return path


def audio_stats(path):
    totals = [0, 0]; peaks = [0, 0]; clips = [0, 0]; frames = 0
    with wave.open(str(path), 'rb') as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (2, 2, 48000):
            raise ValueError('Expected stereo 48 kHz PCM16 WAV')
        expected = audio.getnframes()
        if not 480000 <= expected <= 2880000:
            raise ValueError('Expected 10–60 seconds of audio')
        while raw := audio.readframes(8192):
            if len(raw) % 4:
                raise ValueError('Incomplete stereo samples')
            values = array('h'); values.frombytes(raw)
            if sys.byteorder != 'little': values.byteswap()
            frames += len(values) // 2
            for channel in (0, 1):
                samples = values[channel::2]
                totals[channel] += sum(x*x for x in samples)
                peaks[channel] = max(peaks[channel], max(map(abs, samples), default=0))
                clips[channel] += sum(abs(x) >= 32767 for x in samples)
    if frames != expected:
        raise ValueError('Incomplete WAV')
    return {'frames': frames, 'duration_seconds': frames / 48000,
            'channel_rms': [round(math.sqrt(total / frames), 2) for total in totals],
            'channel_peak': peaks, 'full_scale_samples': clips}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-generated-vst3', action='store_true')
    for name in ('audio', 'host', 'plugin'):
        parser.add_argument('--' + name, required=True, type=Path)
        parser.add_argument('--' + name + '-sha256', required=True)
    args = parser.parse_args()
    if not args.run_generated_vst3:
        parser.error('Explicit --run-generated-vst3 is required')
    if not args.audio.resolve(strict=True).is_relative_to((ROOT / 'data/spikes').resolve(strict=True)):
        parser.error('Audio must be a pinned local spike file')
    audio = checked_file(args.audio, args.audio_sha256)
    host = checked_file(args.host, args.host_sha256)
    plugin = args.plugin.resolve(strict=True)
    binary = plugin / 'Contents/x86_64-linux' / (plugin.stem + '.so')
    checked_file(binary, args.plugin_sha256)
    before = audio_stats(audio)
    if min(before['channel_rms']) < 1:
        raise ValueError('Both input channels must contain audio')
    if not isolation_negative_control(host, plugin, CLASS_ID):
        raise RuntimeError('Isolation negative control failed')
    with tempfile.TemporaryDirectory(prefix='newsrs-generated-vst3-') as directory:
        output = Path(directory) / 'processed.wav'
        result = render_wav(audio, output, host=host, plugin=plugin, class_id=CLASS_ID)
        after = audio_stats(output)
        if before['frames'] != after['frames'] or min(after['channel_rms']) < 1:
            raise RuntimeError('Output duration or channel audio was not preserved')
        checked_file(audio, args.audio_sha256)
        print(json.dumps({'ok':True, 'input_sha256':args.audio_sha256, 'host_sha256':args.host_sha256,
                          'plugin_binary_sha256':args.plugin_sha256, 'isolation_negative_control':True,
                          'source_unchanged':True, 'render':result, 'input':before, 'output':after,
                          'output_temporary':True, 'system_configuration_changed':False}, ensure_ascii=False))


if __name__ == '__main__':
    main()
