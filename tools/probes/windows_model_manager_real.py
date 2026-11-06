"""Download the pinned Q8 and VAE via the application manager in disposable Windows CI."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from newsrs.migrate import upgrade_database
    from newsrs.model_catalog import REVISION, files_for_model
    from newsrs.model_downloads import manager
    from newsrs.windows_files import create_private_directory, hold_directory

    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-real-manager-', dir=runner) as temporary:
        parent = Path(temporary); data = parent/'data'
        with hold_directory(parent): create_private_directory(data)
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        upgrade_database(data/'newsrs.sqlite3')
        started = time.monotonic()
        try:
            with TestClient(app) as client:
                # This acknowledgment exists only in the disposable database.
                if client.post('/api/v1/models/acknowledgment', json={'acknowledge':True}).status_code != 200:
                    raise RuntimeError('Synthetic acknowledgment failed')
                if client.post('/api/v1/models/download', json={'model':'yue2-3b-q8_0'}).status_code != 202:
                    raise RuntimeError('Model preparation did not start')
                deadline = time.monotonic() + 900
                last_report = 0.0
                while time.monotonic() < deadline:
                    status = manager.status()
                    if not status['running']: break
                    if time.monotonic() - last_report >= 15:
                        print(json.dumps({'phase':status['state'], 'file':status['file'], 'bytes':status['bytes']}), flush=True)
                        last_report = time.monotonic()
                    time.sleep(1)
                else: raise RuntimeError('Model preparation timed out: ' + json.dumps(manager.status()))
                if status['state'] != 'complete':
                    raise RuntimeError('Model preparation failed: ' + str(status.get('error')))
                directory = data/'models'/'yue2-gguf'/REVISION
                verified = []
                for item in files_for_model('yue2-3b-q8_0'):
                    path = directory/item.name
                    with path.open('rb') as stream: digest = hashlib.file_digest(stream, 'sha256').hexdigest()
                    if path.stat().st_size != item.size or digest != item.sha256:
                        raise RuntimeError('Prepared model did not match pinned manifest')
                    verified.append({'name':item.name, 'size':item.size, 'sha256':digest})
                print(json.dumps({'application_manager_real_pair_verified':True, 'files':verified,
                                  'elapsed_seconds':round(time.monotonic()-started, 2)}), flush=True)
        finally:
            manager.close()
            if manager._thread and manager._thread.is_alive(): manager._thread.join(timeout=35)


if __name__ == '__main__': main()
