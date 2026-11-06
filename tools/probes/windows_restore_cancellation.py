"""Exercise cancelled upload restoration on an isolated hosted Windows runner."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import threading


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Requires a disposable hosted Windows runner.')
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from newsrs import backup_api
    from newsrs.windows_files import create_private_directory, hold_directory

    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='newsrs-cancel-restore-', dir=runner) as temporary:
        root = Path(temporary)
        incoming, restores = root / 'incoming', root / 'restores'
        with hold_directory(root):
            create_private_directory(incoming)
            create_private_directory(restores)
        started, release = threading.Event(), threading.Event()
        observed = []

        def restore(source, destination):
            started.set()
            if not release.wait(15):
                raise RuntimeError('Synthetic restore timed out')
            observed.append(source.read_bytes())
            return {'synthetic': True}

        class Request:
            headers = {'content-type': 'application/zip'}

            async def stream(self):
                yield b'synthetic archive'

        backup_api._directory = lambda name: {'backup-incoming': incoming, 'restores': restores}[name]
        backup_api.restore_backup = restore

        async def check():
            task = asyncio.create_task(backup_api.restore_upload(Request()))
            try:
                for _ in range(500):
                    if started.is_set() or task.done():
                        break
                    await asyncio.sleep(.01)
                if task.done():
                    await task
                    raise RuntimeError('Synthetic restore ended too early')
                if not started.is_set():
                    raise RuntimeError('Synthetic restore did not start')
                for _ in range(2):
                    task.cancel()
                    await asyncio.sleep(.05)
                    if task.done() or len(list(incoming.iterdir())) != 1:
                        raise RuntimeError('Upload was removed before restore ended')
                release.set()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                else:
                    raise RuntimeError('Cancellation was not propagated')
                if observed != [b'synthetic archive'] or list(incoming.iterdir()) or list(restores.iterdir()):
                    raise RuntimeError('Unexpected synthetic data or leftover files')
            finally:
                release.set()
                if not task.done():
                    try: await task
                    except asyncio.CancelledError: pass

        asyncio.run(check())
    print(json.dumps({'windows_cancelled_restore': True, 'repeated_cancellation': True,
                      'input_kept_until_worker_exit': True, 'upload_cleaned': True}), flush=True)


if __name__ == '__main__': main()
