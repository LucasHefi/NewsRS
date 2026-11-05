#!/usr/bin/env python3
"""Exercise installed bridge manager against disposable test data only."""
import json
import os
from pathlib import Path
import sys


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 2):
        raise SystemExit('Use only the disposable hosted Windows test.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    installed = runner / 'newsrs-installed'
    if Path(sys.executable).resolve(strict=True) != (installed / 'runtime/python.exe').resolve(strict=True):
        raise SystemExit('Expected installed prototype runtime')
    ffmpeg = Path(sys.argv[1]).resolve(strict=True)
    data = Path(os.environ['NEWSRS_DATA_DIR']).resolve(strict=True)
    if ffmpeg != runner / 'newsrs-obs-vst2/ffmpeg.exe' or data != runner / 'newsrs-obs-vst2/data':
        raise SystemExit('Unexpected disposable test paths')
    sys.path.insert(0, str(installed / 'app/backend'))
    from newsrs.obs_hls_runtime import HlsManager
    manager = HlsManager()
    try:
        result = manager._start_windows(str(ffmpeg))
        print(json.dumps(result), flush=True)
        if sys.stdin.buffer.readline(16) != b'stop\n': return 2
        if manager.stop() != {'status':'stopped', 'port':None}: return 2
        return 0
    finally:
        manager.close()


if __name__ == '__main__': sys.exit(main())
