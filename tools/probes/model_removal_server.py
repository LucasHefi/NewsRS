"""Serve synthetic model files in a disposable NewsRS data directory."""
import os
from pathlib import Path
import socket
import sys

root = Path(__file__).resolve().parents[2]
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(root / 'backend'))).resolve(strict=True)
web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', str(root / 'frontend/dist'))).resolve(strict=True)
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory.')
data = Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an absolute, existing and empty test directory.')
os.environ['NEWSRS_DATA_DIR'] = str(data)
os.environ['NEWSRS_MUSIC_WORKER_MODE'] = 'external'
sys.path.insert(0, str(backend))
import newsrs
from newsrs.local_ui import mount_web
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.model_catalog import FILES, MODEL_IDS, REVISION
import uvicorn

if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web / 'index.html').is_file():
    raise SystemExit('Expected backend or web build is unavailable.')
upgrade_database(data / 'newsrs.sqlite3')
directory = data / 'models' / 'yue2-gguf' / REVISION
directory.mkdir(mode=0o700, parents=True)
directory.parent.chmod(0o700); directory.parent.parent.chmod(0o700)
for name, content in ((MODEL_IDS['yue2-3b-q8_0'].name, b'synthetic model'),
                      (MODEL_IDS['yue2-3b-q6_k'].name, b'synthetic other model'),
                      (FILES[1].name, b'synthetic shared vae')):
    target = directory / name; target.write_bytes(content); target.chmod(0o600)
listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin; mount_web(app, web)
print(origin, flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
