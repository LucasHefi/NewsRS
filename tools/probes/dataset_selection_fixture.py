"""Create only disposable, synthetic data for the dataset-selection browser probe."""
import json
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

root = Path(__file__).resolve().parents[2]
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(root / 'backend'))).resolve(strict=True)
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected a disposable test directory.')
test_root = Path(sys.argv[2]).resolve(strict=True)
if (not test_root.is_relative_to(Path(tempfile.gettempdir()).resolve())
        or not test_root.name.startswith('newsrs-dataset-browser-') or any(test_root.iterdir())):
    raise SystemExit('Expected an empty temporary test directory.')
sys.path[:0] = [str(backend), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from newsrs.backup_bundle import create_backup, restore_backup
from test_job_queue import fixture_queue
import newsrs

if not Path(newsrs.__file__).resolve().is_relative_to(backend):
    raise SystemExit('Test backend unavailable.')
data = test_root / 'data'; data.mkdir(mode=0o700)
patch = MonkeyPatch()
_, engine, _, _, client, *_ = fixture_queue(data, patch)
try:
    archive = test_root / 'synthetic-backup.zip'
    create_backup(data, archive)
    restores = data / 'restores'; restores.mkdir(mode=0o700)
    identifier = str(uuid4())
    restore_backup(archive, restores / identifier)
    response = client.post('/api/v1/feeds', json={'title': 'Pouze původní data', 'url': 'https://fixture.example/rss'})
    if response.status_code != 201 or len(client.get('/api/v1/feeds').json()) != 2:
        raise RuntimeError('Synthetic data preparation failed.')
    print(json.dumps({'restore_id': identifier, 'original_feed_count': 2, 'restored_feed_count': 1}), flush=True)
finally:
    client.close(); engine.dispose(); patch.undo()
