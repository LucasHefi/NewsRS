"""Serve a disposable music queue with model checks replaced by test fixtures."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected disposable test data.')
data = Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-submit-ui-') or any(data.iterdir()):
    raise SystemExit('Expected an empty disposable directory.')
sys.path[:0] = [str(root/'backend'), str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.job_queue import JobSpec
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn

patch = MonkeyPatch()
_, engine, queue, spec, client, _, _, _, _ = fixture_queue(data, patch)
try:
    spec = JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 10, 42)
    failed, _ = queue.enqueue('synthetic-failed', spec)
    lease = queue.claim()
    queue.fail(failed.id, lease.token, 'worker_error')
    patch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    patch.setattr('newsrs.music_api.license_for_model', lambda *args: True)
    patch.setattr('newsrs.music_api.model_operation_lock', lambda *args, **kwargs: nullcontext())
    patch.setattr('newsrs.music_api._enqueue_verified_job', lambda data, spec: queue.enqueue(data.request_key, spec))
    listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
    origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin = origin; mount_web(app, root/'frontend/dist')
    print(json.dumps({'origin':origin, 'failed_id':failed.id}), flush=True)
    uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally:
    client.close(); engine.dispose(); patch.undo()
