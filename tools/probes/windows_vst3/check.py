"""Verify the native host and the repository's synthetic VST3 fixture on Windows.

Run only in a disposable test environment: the VST3 binary is native code and
the host is not an isolation boundary. No application data or audio devices
are used. Arguments must name the three binaries built in that environment.
"""
import json
from pathlib import Path
import struct
import subprocess
import sys


def invoke(host, plugin, mode, input_bytes=b''):
    return subprocess.run([str(host), str(plugin), mode], input=input_bytes,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=30, check=False)


def classes(data):
    if data[:8] != b'NRSV3L\x01\x00':
        raise ValueError('Unexpected class list header')
    count, = struct.unpack_from('<I', data, 8)
    if count != 3:
        raise ValueError('Unexpected class count')
    position = 12
    found = {}
    for _ in range(count):
        identifier = data[position:position + 32].decode('ascii')
        position += 32
        strings = []
        for _ in range(3):
            size, = struct.unpack_from('<I', data, position)
            position += 4
            if size > 1024 or position + size > len(data):
                raise ValueError('Invalid class metadata')
            strings.append(data[position:position + size].decode('utf-8'))
            position += size
        if strings[0] in found:
            raise ValueError('Duplicate class name')
        found[strings[0]] = identifier
    if position != len(data) or set(found) != {'Synthetic fixed delay', 'Synthetic changing delay', 'Synthetic excessive delay'}:
        raise ValueError('Unexpected classes or trailing data')
    return found


def verify(host, plugin, realtime_plugin):
    listing = invoke(host, plugin, '--list')
    if listing.returncode:
        raise RuntimeError(f'Class listing failed ({listing.returncode}): {listing.stderr.decode(errors="replace")}')
    found = classes(listing.stdout)
    # Exactly representable stereo values and three 512-frame blocks test both
    # the binary pipe protocol and the fixture's known 513-frame delay.
    samples = [(i % 127 - 63) / 128 for i in range(1536 * 2)]
    samples[0], = struct.unpack('<f', b'\x0a\x00\x00\x3f')  # Detect text-mode newline translation.
    payload = b''.join(struct.pack('<I', 512) + struct.pack('<1024f', *samples[i:i + 1024])
                       for i in range(0, len(samples), 1024)) + struct.pack('<I', 0)
    rendered = invoke(host, plugin, found['Synthetic fixed delay'], payload)
    if rendered.returncode:
        raise RuntimeError(f'Rendering failed ({rendered.returncode}): {rendered.stderr.decode(errors="replace")}')
    if rendered.stdout[:8] != b'NRSV3\x02\x00\x00' or struct.unpack_from('<I', rendered.stdout, 8)[0] != 513:
        raise ValueError('Unexpected processing header or latency')
    position = 12
    output = []
    for _ in range(3):
        if struct.unpack_from('<I', rendered.stdout, position)[0] != 512:
            raise ValueError('Unexpected block length')
        position += 4
        output.extend(struct.unpack_from('<1024f', rendered.stdout, position))
        position += 4096
    if position != len(rendered.stdout) or output != [0.0] * (513 * 2) + samples[:(1536 - 513) * 2]:
        raise ValueError('Synthetic delayed stereo output differs')
    wrong = invoke(host, plugin, '0' * 32)
    changing = invoke(host, plugin, found['Synthetic changing delay'], payload)
    excessive = invoke(host, plugin, found['Synthetic excessive delay'])
    if (wrong.returncode, changing.returncode, excessive.returncode) != (4, 23, 22):
        raise ValueError('Expected invalid-class and latency safeguards did not reject')

    # This fixture requires kRealtime in both setupProcessing and process.
    offline_refused = invoke(host, realtime_plugin, found['Synthetic fixed delay'], payload)
    realtime = invoke(host, realtime_plugin, '--realtime=' + found['Synthetic fixed delay'], payload)
    if offline_refused.returncode != 10 or offline_refused.stdout:
        raise ValueError('Realtime-only fixture accepted offline mode')
    if realtime.returncode or realtime.stdout[:8] != b'NRSV3\x04\x00\x00':
        raise ValueError('Realtime fixture or protocol failed')
    if realtime.stdout[8:] != rendered.stdout[8:]:
        raise ValueError('Realtime synthetic stereo output differs')
    realtime_changing = invoke(host, realtime_plugin, '--realtime=' + found['Synthetic changing delay'], payload)
    realtime_excessive = invoke(host, realtime_plugin, '--realtime=' + found['Synthetic excessive delay'])
    if (realtime_changing.returncode, realtime_excessive.returncode) != (23, 22):
        raise ValueError('Realtime latency safeguards did not reject')
    # Each malformed stream is isolated to its own freshly started host. The
    # protocol header may precede the failure, but no audio block may follow.
    mode = '--realtime=' + found['Synthetic fixed delay']
    malformed = [
        ('missing_count', b'\x01\x00', 13),
        ('oversized_block', struct.pack('<I', 513), 14),
        ('incomplete_stereo_block', struct.pack('<I', 2) + struct.pack('<f', 0.25), 14),
        ('nonfinite_left', struct.pack('<Iff', 1, float('nan'), 0.25), 15),
        ('nonfinite_right', struct.pack('<Iff', 1, 0.25, float('inf')), 15),
    ]
    for name, invalid_payload, code in malformed:
        response = invoke(host, realtime_plugin, mode, invalid_payload)
        if (response.returncode != code or len(response.stdout) != 12
                or response.stdout[:8] != b'NRSV3\x04\x00\x00'):
            raise ValueError('Malformed realtime input was not safely rejected: ' + name)
    after_invalid = invoke(host, realtime_plugin, mode, payload)
    if after_invalid.returncode or after_invalid.stdout != realtime.stdout:
        raise ValueError('Fresh host did not recover after invalid input')
    print(json.dumps({'ok': True, 'platform': sys.platform, 'fixture_classes': len(found),
                      'frames': 1536, 'channels': 2, 'latency_samples': 513,
                      'exact_delayed_output': True, 'invalid_class_rejected': True,
                      'changed_latency_rejected': True, 'excessive_latency_rejected': True,
                      'realtime_mode_verified': True, 'realtime_offline_rejected': True,
                      'realtime_changed_latency_rejected': True, 'realtime_excessive_latency_rejected': True,
                      'malformed_realtime_input_rejected': len(malformed),
                      'no_audio_output_for_bad_input': True, 'fresh_host_after_failure_matches': True}))


def main():
    if sys.platform != 'win32' or len(sys.argv) != 4:
        raise SystemExit('Run only on Windows with the freshly built host and both fixtures.')
    host, plugin, realtime_plugin = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    verify(host, plugin, realtime_plugin)


if __name__ == '__main__':
    main()
