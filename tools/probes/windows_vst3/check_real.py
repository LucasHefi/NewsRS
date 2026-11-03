"""Exercise the pinned DISTRHO 3 Band EQ VST3 in a disposable Windows runner.

This executes third-party native code: use only on a disposable test machine.
The caller must verify the downloaded archive and extracted plugin hashes.
"""
import json
import math
from pathlib import Path
import struct
import sys

from check import invoke


def main():
    if sys.platform != 'win32' or len(sys.argv) != 3:
        raise SystemExit('Run only on Windows with the freshly built host and verified test effect.')
    host, plugin = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    listing = invoke(host, plugin, '--list')
    if listing.returncode:
        raise RuntimeError(f'Plugin listing failed ({listing.returncode}): {listing.stderr.decode(errors="replace")}')
    data = listing.stdout
    if data[:8] != b'NRSV3L\x01\x00' or struct.unpack_from('<I', data, 8)[0] != 1:
        raise ValueError('Expected exactly one VST3 audio class')
    identifier = data[12:44].decode('ascii')
    position = 44
    strings = []
    for _ in range(3):
        size, = struct.unpack_from('<I', data, position)
        position += 4
        if size > 1024 or position + size > len(data):
            raise ValueError('Invalid class metadata')
        strings.append(data[position:position + size].decode('utf-8'))
        position += size
    if position != len(data) or strings[:2] != ['3 Band EQ', 'DISTRHO']:
        raise ValueError('Unexpected effect identity')
    frames = 4096
    samples = [0.2 * math.sin(2 * math.pi * (440 if channel == 0 else 660) * frame / 48000)
               for frame in range(frames) for channel in range(2)]
    payload = b''.join(struct.pack('<I', 512) + struct.pack('<1024f', *samples[i:i + 1024])
                       for i in range(0, len(samples), 1024)) + struct.pack('<I', 0)
    rendered = invoke(host, plugin, identifier, payload)
    if rendered.returncode:
        raise RuntimeError(f'Plugin processing failed ({rendered.returncode}): {rendered.stderr.decode(errors="replace")}')
    if rendered.stdout[:8] != b'NRSV3\x02\x00\x00':
        raise ValueError('Unexpected processing header')
    latency, = struct.unpack_from('<I', rendered.stdout, 8)
    position = 12
    output = []
    for _ in range(frames // 512):
        if struct.unpack_from('<I', rendered.stdout, position)[0] != 512:
            raise ValueError('Unexpected block length')
        position += 4
        output.extend(struct.unpack_from('<1024f', rendered.stdout, position))
        position += 4096
    if position != len(rendered.stdout) or not all(math.isfinite(value) and abs(value) < 4 for value in output):
        raise ValueError('Invalid stereo output')
    rms = [math.sqrt(sum(value * value for value in output[channel::2]) / frames) for channel in range(2)]
    if not all(value > 0.001 for value in rms):
        raise ValueError('Stereo output is silent')
    print(json.dumps({'ok': True, 'name': strings[0], 'vendor': strings[1], 'version': strings[2],
                      'class_id': identifier, 'frames': frames, 'channels': 2,
                      'latency_samples': latency, 'output_rms': rms,
                      'finite_bounded_output': True}))


if __name__ == '__main__':
    main()
