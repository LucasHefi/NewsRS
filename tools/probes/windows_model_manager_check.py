"""Exercise the application Windows model manager with disposable synthetic files."""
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
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from newsrs.migrate import upgrade_database
    from newsrs.model_catalog import ModelFile
    from newsrs.model_downloads import DownloadError, manager
    from newsrs.windows_files import create_private_directory, hold_directory
    import newsrs.windows_model_manager as module
    import newsrs.windows_model_removal as removal
    import newsrs.models_api as models_api
    from newsrs.windows_bridge_lock import hold_model_preparation_lock, hold_music_worker_lock

    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-model-manager-', dir=runner) as temporary:
        parent = Path(temporary); data = parent/'data'
        with hold_directory(parent): create_private_directory(data)
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        upgrade_database(data/'newsrs.sqlite3')
        payload = b'NewsRS synthetic model data.' * 100000
        digest = hashlib.sha256(payload).hexdigest()
        first = ModelFile('synthetic-model.gguf', len(payload), digest, 'test')
        second = ModelFile('synthetic-vae.gguf', len(payload), digest, 'test')
        model_id = 'yue2-3b-q8_0'
        module.MODEL_IDS = {model_id:first}
        models_api.MODEL_IDS = {model_id:first}
        removal.MODEL_IDS = {model_id:first}
        removal.files_for_model = lambda _: (first, second)
        module.files_for_model = lambda _: (first, second)
        gate = Event(); started = Event(); calls = []
        class Partial(httpx.SyncByteStream):
            def __iter__(self):
                yield payload[:1024*1024]
                started.set()
                if not gate.wait(20): raise RuntimeError('Test did not release transfer')
                yield payload[1024*1024:]
        def handler(request):
            name = request.url.path.rsplit('/', 1)[-1]
            offset = request.headers.get('range')
            calls.append((name, offset))
            if name == first.name and offset is None:
                return httpx.Response(200, stream=Partial())
            if offset:
                start = int(offset.removeprefix('bytes=').removesuffix('-'))
                return httpx.Response(206, headers={'Content-Range':f'bytes {start}-{len(payload)-1}/{len(payload)}'}, content=payload[start:])
            return httpx.Response(200, content=payload)
        manager._client_factory = lambda **kwargs: httpx.Client(transport=httpx.MockTransport(handler), **kwargs)
        try:
            with TestClient(app, client=('127.0.0.1', 1234)) as client:
                if client.post('/api/v1/models/download').status_code != 409:
                    raise RuntimeError('Model consent was bypassed')
                if client.post('/api/v1/models/acknowledgment', json={'acknowledge':True}).status_code != 200:
                    raise RuntimeError('Synthetic model acknowledgment failed')
                if client.post('/api/v1/models/download').status_code != 202 or not started.wait(15):
                    raise RuntimeError('Synthetic download did not start')
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and manager.status()['bytes'] < 1024*1024: time.sleep(.05)
                if manager.status()['bytes'] != 1024*1024:
                    raise RuntimeError('Progress was not observable')
                if client.post('/api/v1/models/download/reset', json={'confirm':True,'model':model_id}).status_code != 409:
                    raise RuntimeError('Reset ignored an active download')
                other = module.WindowsDownloadManager()
                if not other.status()['external']:
                    raise RuntimeError('Other manager did not observe the lock')
                try: other.start()
                except DownloadError as error:
                    if 'jiné instanci' not in str(error): raise
                else: raise RuntimeError('Concurrent manager was accepted')
                if client.post('/api/v1/models/download/cancel').status_code != 200:
                    raise RuntimeError('Cancellation was not accepted')
                gate.set(); manager._thread.join(timeout=20)
                if manager._thread.is_alive() or manager.status()['state'] != 'cancelled':
                    raise RuntimeError('Cancellation did not complete')
                directory = data/'models'/'yue2-gguf'/module.REVISION
                if (directory/first.name).exists() or (directory/(first.name+'.part')).stat().st_size != 1024*1024:
                    raise RuntimeError('Cancelled partial was not retained')
                if client.post('/api/v1/models/download').status_code != 202:
                    raise RuntimeError('Resume did not start')
                manager._thread.join(timeout=30)
                if manager._thread.is_alive() or manager.status()['state'] != 'complete':
                    raise RuntimeError('Resume did not complete')
                if any((directory/item.name).read_bytes() != payload for item in (first, second)):
                    raise RuntimeError('Prepared model bytes differ')
                if (first.name, 'bytes=1048576-') not in calls:
                    raise RuntimeError('Resume did not request the expected range')
                first_partial = directory/(first.name+'.part'); second_partial = directory/(second.name+'.part')
                first_partial.write_bytes(b'partial'); second_partial.write_bytes(b'vae partial')
                reset = lambda confirm: client.post('/api/v1/models/download/reset', json={'confirm':confirm,'model':model_id})
                if reset(False).status_code != 422: raise RuntimeError('Reset confirmation was bypassed')
                with hold_model_preparation_lock(directory):
                    if reset(True).status_code != 409: raise RuntimeError('Reset ignored the preparation lock')
                second_partial.unlink()
                outside_partial = data/'outside-partial'; outside_partial.write_bytes(b'outside')
                os.link(outside_partial, second_partial)
                if reset(True).status_code != 409 or first_partial.read_bytes() != b'partial' or outside_partial.read_bytes() != b'outside':
                    raise RuntimeError('Unsafe partial was accepted or earlier file was deleted')
                second_partial.unlink(); second_partial.write_bytes(b'vae partial')
                response = reset(True)
                if (response.status_code != 200 or response.json()['removed_bytes'] != 18
                        or first_partial.exists() or second_partial.exists()
                        or any((directory/item.name).read_bytes() != payload for item in (first, second))):
                    raise RuntimeError('Reset did not preserve completed files')
                def token():
                    return client.get('/api/v1/models').json()['variants'][0]['sources'][1]['removal_identity']
                def remove(identity, confirm=True):
                    return client.post('/api/v1/models/managed/remove', json={
                        'model':model_id, 'expected_identity':identity, 'confirm':confirm})
                original = token()
                if not original or remove(original, False).status_code != 422:
                    raise RuntimeError('Removal confirmation was bypassed')
                with hold_model_preparation_lock(directory):
                    if remove(original).status_code != 409: raise RuntimeError('Removal ignored preparation lock')
                with hold_music_worker_lock(data):
                    if remove(original).status_code != 409: raise RuntimeError('Removal ignored worker lock')
                (directory/first.name).write_bytes(b'changed')
                if remove(original).status_code != 409 or not (directory/first.name).exists():
                    raise RuntimeError('Changed file was removed')
                new_token = token()
                outside = data/'outside-model.gguf'; outside.write_bytes(b'outside')
                (directory/first.name).unlink()
                os.link(outside, directory/first.name)
                if token() is not None or remove(new_token).status_code != 409 or outside.read_bytes() != b'outside':
                    raise RuntimeError('Hard-linked model was accepted')
                (directory/first.name).unlink()
                (directory/first.name).write_bytes(b'changed')
                other = directory/'other-variant.gguf'; other.write_bytes(b'other')
                track = data/'finished-track.wav'; track.write_bytes(b'track')
                new_token = token()
                response = remove(new_token)
                if (response.status_code != 200 or response.json()['removed_bytes'] != 7
                        or (directory/first.name).exists() or (directory/second.name).read_bytes() != payload
                        or other.read_bytes() != b'other' or track.read_bytes() != b'track'):
                    raise RuntimeError('Removal did not preserve other files')
                print(json.dumps({'consent_required':True, 'progress_observed':True,
                                  'other_manager_excluded':True, 'cancel_kept_partial':True,
                                  'resumed_two_files_verified':True, 'safe_removal_verified':True,
                                  'partial_reset_verified':True}), flush=True)
        finally:
            gate.set(); manager.close()


if __name__ == '__main__': main()
