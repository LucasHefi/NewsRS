"""Create a private interrupted-job fixture with a complete and an incomplete partial WAV."""
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from uuid import uuid4
import wave

root = Path(__file__).resolve().parents[2]
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(root / 'backend'))).resolve(strict=True)
web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', str(root / 'frontend/dist'))).resolve(strict=True)
if len(sys.argv) not in (3, 4) or sys.argv[1] not in ('--disposable-test-data', '--seed-only') or (len(sys.argv) == 4 and sys.argv[3] != '--with-final'): raise SystemExit('Expected disposable test data')
seed = sys.argv[1] == '--seed-only'
data = Path(sys.argv[2]).resolve(strict=True)
valid = (data.parent.name.startswith('newsrs-flatpak-bundle-') and data.name == 'newsrs-data') if seed else data.name.startswith('newsrs-partial-recovery-')
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not valid or any(data.iterdir()):
    raise SystemExit('Expected empty temporary test directory')
sys.path[:0] = [str(backend), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.main import app
from newsrs.local_ui import mount_web
import newsrs, uvicorn
if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web / 'index.html').is_file(): raise SystemExit('Invalid backend or UI')
patch = MonkeyPatch(); _, engine, queue, spec, client, *_ = fixture_queue(data, patch)
try:
    job, _ = queue.enqueue('partial-browser-fixture', spec); lease = queue.claim()
    folder = data / 'music-artifacts'; folder.mkdir(mode=0o700, exist_ok=True)
    complete = folder / f'.{job.id}.{lease.token}.partial'
    with wave.open(str(complete), 'wb') as audio:
        audio.setparams((2,2,48000,0,'NONE','not compressed')); audio.writeframes(bytes(48000 * 4))
    complete.chmod(0o600)
    incomplete = folder / f'.{job.id}.{uuid4()}.partial'; incomplete.write_bytes(complete.read_bytes()[:-1]); incomplete.chmod(0o600)
    if '--with-final' in sys.argv:
        final = folder / f'{job.id}.wav'; final.write_bytes(complete.read_bytes()); final.chmod(0o600)
    queue.fail(job.id, lease.token, 'worker_error')
    completed = make_track(data, queue, spec, 'completed-browser-fixture')
    completed_file = folder / f'{completed}.wav'; completed_file.chmod(0o600)
    os.link(completed_file, folder / f'.{completed}.{uuid4()}.partial')
    evidence = {'completed_id':completed, 'job_id':job.id, 'expected_sha256':hashlib.sha256(complete.read_bytes()).hexdigest()}
    if seed:
        print(json.dumps(evidence), flush=True)
    else:
        listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
        origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
        app.state.desktop_origin = origin; mount_web(app, web)
        print(json.dumps({'url':origin, **evidence}), flush=True)
        uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally:
    client.close(); engine.dispose(); patch.undo()
