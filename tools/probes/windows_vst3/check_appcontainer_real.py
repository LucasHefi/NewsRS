"""Check the pinned third-party VST3 inside a disposable Windows AppContainer."""
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile

from check import invoke
from appcontainer_stream import exercise as exercise_stream


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 4):
        raise SystemExit('Requires a disposable hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    probe, host, bundle = (Path(value).resolve(strict=True) for value in sys.argv[1:])
    binary = bundle/'Contents'/'x86_64-win'/'3BandEQ.vst3'
    if (not all(path.is_relative_to(runner) for path in (probe, host, bundle, binary.resolve(strict=True)))
            or probe.name != 'newsrs_vst3_appcontainer_probe.exe'
            or host.name != 'newsrs_vst3_host.exe' or bundle.name != '3BandEQ.vst3'):
        raise SystemExit('Expected the test binaries within RUNNER_TEMP.')
    if hashlib.sha256(binary.read_bytes()).hexdigest() != '6ee75ed5a854d4e939c3ca1abfcf15ae58889a1682cc1620851ea7c4754f7bbf':
        raise SystemExit('Unexpected third-party binary hash.')
    listing = invoke(host, bundle, '--list')
    data = listing.stdout
    if listing.returncode or data[:12] != b'NRSV3L\x01\x00\x01\x00\x00\x00':
        raise RuntimeError('Unrestricted third-party class scan failed')
    identifier = data[12:44].decode('ascii')
    if len(identifier) != 32 or any(c not in '0123456789abcdefABCDEF' for c in identifier):
        raise RuntimeError('Unexpected class identifier')
    frames = 4096
    samples = [0.2 * math.sin(2 * math.pi * (440 if channel == 0 else 660) * frame / 48000)
               for frame in range(frames) for channel in range(2)]
    payload = b''.join(struct.pack('<I', 512) + struct.pack('<1024f', *samples[i:i + 1024])
                       for i in range(0, len(samples), 1024)) + struct.pack('<I', 0)
    control = invoke(host, bundle, '--realtime=' + identifier, payload)
    if control.returncode or control.stdout[:8] != b'NRSV3\x04\x00\x00':
        raise RuntimeError('Unrestricted third-party realtime-mode control failed')
    position = 12
    output = []
    for _ in range(frames // 512):
        if struct.unpack_from('<I', control.stdout, position)[0] != 512:
            raise RuntimeError('Unexpected realtime block length')
        position += 4
        output.extend(struct.unpack_from('<1024f', control.stdout, position))
        position += 4096
    if (position != len(control.stdout) or not all(math.isfinite(value) and abs(value) < 4 for value in output)
            or any(math.sqrt(sum(value * value for value in output[channel::2]) / frames) <= 0.001
                   for channel in range(2))):
        raise RuntimeError('Unexpected or silent realtime stereo output')
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]/'backend'))
    from newsrs.windows_files import create_private_directory, hold_directory
    with tempfile.TemporaryDirectory(prefix='newsrs-appcontainer-real-', dir=runner) as temporary:
        root = Path(temporary); app = root/'app'; private = root/'private'
        with hold_directory(root):
            create_private_directory(app); create_private_directory(private)
        executable = app/'probe.exe'; shutil.copyfile(probe, executable)
        host_copy = app/'host.exe'; shutil.copyfile(host, host_copy)
        bundle_copy = app/'3BandEQ.vst3'; dest = bundle_copy/'Contents'/'x86_64-win'
        dest.mkdir(parents=True); shutil.copyfile(binary, dest/'3BandEQ.vst3')
        secret = private/'synthetic-secret'; secret.write_bytes(b'synthetic-only')
        audio_input = private/'input'; audio_input.write_bytes(payload)
        with closing(socket.socket()) as listener:
            listener.bind(('127.0.0.1', 0)); listener.listen(4)
            for mode, source, output in [('--list', 'NUL', private/'listing'),
                                          ('--realtime='+identifier, str(audio_input), private/'audio')]:
                result = subprocess.run([str(executable), str(executable), str(app), str(secret), str(listener.getsockname()[1]),
                                         str(host_copy), str(bundle_copy), str(output), mode, source],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
                if result.returncode:
                    raise RuntimeError(f'AppContainer probe failed ({result.returncode}): ' + result.stderr.decode(errors='replace')[-500:])
                if json.loads(result.stdout) != {'appcontainer_file_network_negative_controls':True, 'profile_removed':True}:
                    raise RuntimeError('Unexpected probe result')
            incremental_blocks = exercise_stream(executable, app, secret, listener.getsockname()[1], host_copy,
                bundle_copy, private/'streamed-audio', '--realtime='+identifier, payload, control.stdout)
        if (private/'listing').read_bytes() != data or (private/'audio').read_bytes() != control.stdout:
            raise RuntimeError('Restricted effect output differs from unrestricted control')
        if secret.read_bytes() != b'synthetic-only' or (app/'child-write-test').exists():
            raise RuntimeError('Probe unexpectedly changed test files')
    print(json.dumps({'pinned_third_party_vst3_appcontainer_matches_control':True, 'frames':frames,
        'incremental_blocks_observed_before_input_end':incremental_blocks}), flush=True)


if __name__ == '__main__': main()
