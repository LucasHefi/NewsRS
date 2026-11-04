#!/usr/bin/env python3
"""Exercise the packaged OBS stream-control UI against a synthetic OBS."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[2]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package',type=Path,required=True)
    parser.add_argument('--expected-sha256',required=True)
    parser.add_argument('--chromium',type=Path,required=True)
    parser.add_argument('--run-synthetic-local',action='store_true')
    args=parser.parse_args()
    if not args.run_synthetic_local or not args.chromium.is_absolute() or not args.chromium.is_file():
        parser.error('Explicit synthetic test and absolute Chromium executable required.')
    package=args.package.resolve(strict=True);digest=hashlib.sha256(package.read_bytes()).hexdigest()
    if not re.fullmatch('[a-f0-9]{64}',args.expected_sha256) or digest!=args.expected_sha256:
        parser.error('Package hash mismatch.')
    with tempfile.TemporaryDirectory(prefix='newsrs-deb-stream-ui-') as directory:
        extracted=Path(directory)/'package';extracted.mkdir()
        subprocess.run(['dpkg-deb','--extract',str(package),str(extracted)],check=True,timeout=30)
        backend=extracted/'usr/lib/newsrs-prototype/python';web=extracted/'usr/share/newsrs-prototype/web'
        env=os.environ.copy();env.update(NEWSRS_TEST_BACKEND_ROOT=str(backend),NEWSRS_TEST_WEB_ROOT=str(web))
        test=subprocess.run(['node',str(ROOT/'tools/probes/obs_stream_destination_browser.cjs'),
            '--run-disposable-browser','--chromium',str(args.chromium)],env=env,capture_output=True,text=True,timeout=90)
        if test.returncode:raise RuntimeError('Browser test failed: '+test.stderr[-1500:])
        result=json.loads(test.stdout)
        if not result.get('ok'):raise RuntimeError('Browser verification failed.')
        print(json.dumps({'package_sha256':digest,'unpacked_deb_backend_and_ui':True,
                          'system_installation':False,'browser':result}))
    return 0


if __name__=='__main__':raise SystemExit(main())
