"""Serve one disposable generated-track fixture with a real NewsRS API."""
from hashlib import sha256
import os
from pathlib import Path
import socket
import sys
import wave

root = Path(__file__).resolve().parents[2]
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(root / 'backend'))).resolve(strict=True)
web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', str(root / 'frontend/dist'))).resolve(strict=True)
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory.')
data = Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an absolute, existing and empty test directory.')
sys.path[:0] = [str(backend), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.job_queue import JobSpec
from newsrs.main import app
from newsrs.local_ui import mount_web
import newsrs
import uvicorn

if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web / 'index.html').is_file():
    raise SystemExit('Expected backend or web build is unavailable.')
patch = MonkeyPatch()
_, engine, queue, spec, client, *_ = fixture_queue(data, patch)
job, _ = queue.enqueue('track-duration-fixture', JobSpec(spec.lyric_revision_id, 'yue2', 'model', 45, 42))
lease = queue.claim()
folder = data / 'music-artifacts'; folder.mkdir(mode=0o700, exist_ok=True)
audio = folder / f'{job.id}.wav'
frames = 1772096
with wave.open(str(audio), 'wb') as out:
    out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000)
    for _ in range(frames // 4096): out.writeframesraw(b'\0' * (4096 * 4))
    out.writeframesraw(b'\0' * ((frames % 4096) * 4))
audio.chmod(0o600)
raw = audio.read_bytes()
queue.finish_artifact(job.id, lease.token, sha256(raw).hexdigest(),
                      {'bytes': len(raw), 'frames': frames, 'sample_rate': 48000, 'channels': 2, 'sample_width': 2})
listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin; mount_web(app, web)
print(origin, flush=True)
try: uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally: engine.dispose(); patch.undo()
