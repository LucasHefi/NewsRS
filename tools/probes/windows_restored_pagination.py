"""Check older restored dataset selection on a disposable hosted Windows runner."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from uuid import UUID


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
        raise SystemExit('Requires a disposable hosted Windows runner.')
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from newsrs.migrate import upgrade_database
    from newsrs.windows_files import create_private_directory, hold_directory
    from newsrs.backup_api import _directory
    from newsrs.backup_bundle import create_backup
    from newsrs.dataset_selection import configure_launcher

    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='newsrs-restored-pages-', dir=runner) as temporary:
        parent = Path(temporary)
        root = parent / 'data'
        with hold_directory(parent): create_private_directory(root)
        os.environ['NEWSRS_DATA_DIR'] = str(root)
        os.environ.pop('NEWSRS_BASE_DATA_DIR', None)
        os.environ.pop('NEWSRS_DATASET_SWITCH_LAUNCHER', None)
        upgrade_database(root / 'newsrs.sqlite3')
        configure_launcher()
        restores = root / 'restores'
        with hold_directory(root): create_private_directory(restores)
        ids = [str(UUID(int=index+1)) for index in range(201)]
        for index, identifier in enumerate(ids):
            directory = restores / identifier
            with hold_directory(restores): create_private_directory(directory)
            database = directory / 'newsrs.sqlite3'
            if index == 0:
                shutil.copyfile(root / 'newsrs.sqlite3', database)
            else:
                database.write_bytes(b'synthetic placeholder')
            os.utime(database, (1600000000 + index, 1600000000 + index))
        with TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234)) as client:
            first = client.get('/api/v1/backups?restore_offset=0').json()
            second = client.get('/api/v1/backups?restore_offset=200').json()
            assert first['restore_offset'] == 0 and first['next_restore_offset'] == 200
            assert second['restore_offset'] == 200 and second['next_restore_offset'] is None
            assert [item['id'] for item in first['restores'] + second['restores']] == list(reversed(ids))
            assert client.get('/api/v1/backups?restore_offset=-1').status_code == 422
            state = client.get('/api/v1/backups/selection').json()
            selected = client.post('/api/v1/backups/selection', json={'target': ids[0], 'expected_revision': state['revision']})
            assert selected.status_code == 200, selected.text
            assert selected.json()['next'] == 'restores/' + ids[0]
            archive_id = str(UUID(int=500))
            archive = _directory('backups') / (archive_id + '.zip')
            create_backup(root, archive)
            original = archive.read_bytes()
            direct = client.post(f'/api/v1/backups/{archive_id}/restore-local')
            assert direct.status_code == 200, direct.text
            recovered = Path(direct.json()['directory'])
            assert recovered.parent == restores and (recovered / 'newsrs.sqlite3').is_file()
            assert archive.read_bytes() == original and not (root / 'backup-incoming').exists()
        configure_launcher()
        assert Path(os.environ['NEWSRS_DATA_DIR']).resolve() == (restores / ids[0]).resolve()
        assert (root / 'newsrs.sqlite3').is_file()
    print(json.dumps({'windows_restored_pages': True, 'private_synthetic_data': True,
                      'older_valid_dataset_selected': True, 'launcher_reloaded_selection': True,
                      'local_backup_restored_without_upload': True,
                      'actual_application_restart': False}), flush=True)


if __name__ == '__main__': main()
