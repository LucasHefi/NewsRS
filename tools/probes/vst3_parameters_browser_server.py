"""Serve a disposable synthetic VST3 UI scenario only."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sys

root = Path(__file__).resolve().parents[2]
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(root / 'backend'))).resolve(strict=True)
web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', str(root / 'frontend/dist'))).resolve(strict=True)
if len(sys.argv) != 7 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data DIR HOST HOST_SHA PLUGIN PLUGIN_SHA.')
data, host, host_sha, plugin, plugin_sha = Path(sys.argv[2]), Path(sys.argv[3]).resolve(strict=True), sys.argv[4], Path(sys.argv[5]).resolve(strict=True), sys.argv[6]
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()) or plugin.suffix != '.vst3':
    raise SystemExit('Expected empty data directory and a VST3 bundle.')
binary = plugin / 'Contents/x86_64-linux' / (plugin.stem + '.so')
if hashlib.sha256(host.read_bytes()).hexdigest() != host_sha or hashlib.sha256(binary.read_bytes()).hexdigest() != plugin_sha:
    raise SystemExit('Test host or plugin hash mismatch.')
host_copy = data / 'host'; shutil.copyfile(host, host_copy); host_copy.chmod(0o500)
plugin_copy = data / plugin.name; shutil.copytree(plugin, plugin_copy, symlinks=True)
database = data / 'application'; database.mkdir(mode=0o700)
sys.path[:0] = [str(backend), str(root / 'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.main import app
from newsrs.local_ui import mount_web
import newsrs
import uvicorn

if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web / 'index.html').is_file():
    raise SystemExit('Expected backend or web build is unavailable.')
patch = MonkeyPatch(); _, engine, queue, spec, client, *_ = fixture_queue(database, patch)
track = make_track(database, queue, spec, 'synthetic-vst3-ui')
assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin; mount_web(app, web)
print(json.dumps({'origin': origin, 'host': str(host_copy), 'plugin': str(plugin_copy), 'track': track}), flush=True)
try: uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
finally: engine.dispose(); patch.undo()
