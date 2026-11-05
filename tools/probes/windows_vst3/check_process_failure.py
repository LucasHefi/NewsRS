"""Exercise controlled effect failure in fresh, disposable Windows host processes.

The synthetic fixtures terminate or stall on their second processing block.
This tests a probe's process handling, not the application's audio supervisor.
"""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

from check import classes, invoke


def main():
    if sys.platform != 'win32' or len(sys.argv) != 5:
        raise SystemExit('Use only on Windows with the four freshly built test binaries.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    host, healthy, crash, stall = (Path(value).resolve(strict=True) for value in sys.argv[1:])
    names = ('newsrs_vst3_host.exe', 'newsrs_vst3_realtime_fixture.dll',
             'newsrs_vst3_crash_fixture.dll', 'newsrs_vst3_stall_fixture.dll')
    if any(not path.is_relative_to(runner) or path.name != name for path, name in zip((host, healthy, crash, stall), names)):
        raise SystemExit('Only freshly built test binaries in RUNNER_TEMP are allowed.')
    listing = invoke(host, healthy, '--list')
    if listing.returncode:
        raise RuntimeError('Synthetic fixture listing failed')
    mode = '--realtime=' + classes(listing.stdout)['Synthetic fixed delay']
    block = struct.pack('<I', 512) + struct.pack('<1024f', *([0.25, -0.25] * 512))
    payload = block * 2 + struct.pack('<I', 0)
    reference = invoke(host, healthy, mode, payload)
    if reference.returncode or reference.stdout[:8] != b'NRSV3\x04\x00\x00' or len(reference.stdout) != 12 + 2 * (4 + 4096):
        raise RuntimeError('Healthy reference failed')
    first = reference.stdout[:12 + 4 + 4096]
    crashed = invoke(host, crash, mode, payload)
    if crashed.returncode != 71 or crashed.stdout != first:
        raise RuntimeError('Failure did not terminate after exactly one completed block')
    try:
        subprocess.run([str(host), str(stall), mode], input=payload, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=2, check=False)
    except subprocess.TimeoutExpired as timeout:
        if timeout.output != first:
            raise RuntimeError('Stall did not occur after exactly one completed block') from None
    else:
        raise RuntimeError('Stalled effect unexpectedly completed')
    recovered = invoke(host, healthy, mode, payload)
    if recovered.returncode or recovered.stdout != reference.stdout:
        raise RuntimeError('Fresh host did not reproduce the healthy output')
    print(json.dumps({'ok': True, 'platform': sys.platform, 'controlled_failure_exit': 71,
                      'completed_blocks_before_each_failure': 1, 'stalled_process_killed_by_test_timeout': True,
                      'fresh_healthy_process_matches': True, 'product_supervisor_tested': False}))


if __name__ == '__main__':
    main()
