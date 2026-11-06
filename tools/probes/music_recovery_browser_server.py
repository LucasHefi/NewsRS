"""Disposable local application and synthetic locked queue worker for browser recovery."""
import json
from contextlib import nullcontext
from pathlib import Path
import socket
import sys
import threading
from multiprocessing import get_context

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory')
data = Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an empty disposable directory')
sys.path[:0] = [str(root / 'backend'), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue, child_claim_with_worker_lock
from newsrs.local_ui import mount_web
from newsrs.job_queue import JobSpec
from newsrs.main import app
import uvicorn

patch = MonkeyPatch()
database, engine, queue, spec, *_ = fixture_queue(data, patch)
spec = JobSpec(spec.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 10, 42, style='Synthetic recovery test', steps=8)
patch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
patch.setattr('newsrs.music_api.license_for_model', lambda *args: True)
patch.setattr('newsrs.music_api.model_operation_lock', lambda *args, **kwargs: nullcontext())
patch.setattr('newsrs.music_api._enqueue_verified_job', lambda data, spec: queue.enqueue(data.request_key, spec))
job, _ = queue.enqueue('browser-recovery-fixture', spec)
ctx = get_context('fork')
parent, child = ctx.Pipe()
process = ctx.Process(target=child_claim_with_worker_lock, args=(database, child))
process.start(); child.close()
if not parent.poll(15) or parent.recv() != job.id:
    process.terminate(); process.join(10)
    raise SystemExit('Synthetic worker did not claim the expected job')
stop = threading.Event()
def control():
    while not stop.wait(.1):
        if (data / 'terminate-synthetic-worker').is_file():
            process.terminate(); process.join(10)
            return
threading.Thread(target=control, daemon=True).start()
listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin
mount_web(app, root / 'frontend/dist')
print(json.dumps({'origin': origin, 'job_id': job.id}), flush=True)
try:
    uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally:
    stop.set()
    if process.is_alive(): process.terminate(); process.join(10)
    parent.close(); engine.dispose(); patch.undo()
