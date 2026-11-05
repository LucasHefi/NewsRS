"""Verify the internal downloader against a pinned VAE on a disposable runner."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import time

import httpx


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 1):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    from newsrs.model_catalog import FILES
    from newsrs.model_downloads import DownloadCancelled
    from newsrs.windows_files import create_private_directory, hold_directory
    from newsrs.windows_model_download import download_one

    item = FILES[1]
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-real-model-', dir=runner) as temporary:
        parent = Path(temporary); target = parent / 'models'
        with hold_directory(parent): create_private_directory(target)
        cancel = Event(); ranges = []; statuses = []
        def on_request(request): ranges.append(request.headers.get('range'))
        def on_response(response): statuses.append(response.status_code)
        def stop(_name, phase, count):
            if phase == 'downloading' and count >= 4 * 1024 * 1024: cancel.set()
        start = time.monotonic()
        with httpx.Client(timeout=httpx.Timeout(120, connect=30), trust_env=True,
                          event_hooks={'request': [on_request], 'response': [on_response]}) as client:
            try: download_one(client, target, item, cancel, stop)
            except DownloadCancelled: pass
            else: raise RuntimeError('Real transfer did not stop as requested')
            partial = target / (item.name + '.part')
            offset = partial.stat().st_size
            if not 0 < offset < item.size or (target / item.name).exists():
                raise RuntimeError('Interrupted transfer did not leave a partial file')
            ranges.clear(); statuses.clear(); cancel.clear()
            download_one(client, target, item, cancel, lambda *_: None)
            if f'bytes={offset}-' not in ranges:
                raise RuntimeError('Resume request did not include the expected range')
            final = target / item.name
            digest = hashlib.sha256()
            with final.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''): digest.update(block)
            if partial.exists() or final.stat().st_size != item.size or digest.hexdigest() != item.sha256:
                raise RuntimeError('Final VAE differs from the pinned manifest')
            print(json.dumps({'file': item.name, 'bytes': item.size, 'interrupted_bytes': offset,
                              'resume_http_statuses': statuses, 'sha256_verified': True,
                              'elapsed_seconds': round(time.monotonic() - start, 2)}), flush=True)


if __name__ == '__main__': main()
