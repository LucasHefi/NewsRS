#!/usr/bin/env python3
"""Test packaged DEB backend and UI with temporary synthetic queue data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--chromium', type=Path, required=True)
    parser.add_argument('--run-synthetic-local', action='store_true')
    args=parser.parse_args()
    if not args.run_synthetic_local or not args.chromium.is_absolute() or not args.chromium.is_file():
        parser.error('A disposable test and an absolute Chromium executable are required.')
    package=args.package.resolve(strict=True)
    digest=hashlib.sha256(package.read_bytes()).hexdigest()
    if not re.fullmatch('[a-f0-9]{64}',args.expected_sha256) or digest!=args.expected_sha256:
        parser.error('Package hash does not match.')
    with tempfile.TemporaryDirectory(prefix='newsrs-deb-queue-') as temporary:
        extracted=Path(temporary)/'package';extracted.mkdir()
        subprocess.run(['dpkg-deb','--extract',str(package),str(extracted)],check=True,timeout=30)
        backend=extracted/'usr/lib/newsrs-prototype/python';web=extracted/'usr/share/newsrs-prototype/web'
        if not (backend/'newsrs/music_api.py').is_file() or not (web/'index.html').is_file():
            raise RuntimeError('Expected packaged backend and frontend are absent.')
        env=os.environ.copy()
        env.update(NEWSRS_TEST_BACKEND_ROOT=str(backend),NEWSRS_TEST_WEB_ROOT=str(web))
        trial=subprocess.run(['node',str(ROOT/'tools/probes/music_queue_visibility_browser.cjs'),
                              '--run-disposable-browser','--chromium',str(args.chromium)],
                             env=env,capture_output=True,text=True,timeout=90)
        if trial.returncode:
            raise RuntimeError('Disposable browser test failed: '+trial.stderr[-1500:])
        result=json.loads(trial.stdout)
        if not result.get('ok') or not result.get('packaged_backend_and_ui'):
            raise RuntimeError('Packaged browser verification failed.')
        print(json.dumps({'package_sha256':digest,'system_installation':False,'browser':result}))
    return 0

if __name__=='__main__':
    raise SystemExit(main())
