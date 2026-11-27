"""Disposable model manager with tiny synthetic manifest and transport."""
import errno
import hashlib
import os
from pathlib import Path
import socket
import sys

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data': raise SystemExit('Disposable data required')
data = Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()): raise SystemExit('Empty directory required')
os.environ['NEWSRS_DATA_DIR'] = str(data)
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', root / 'backend')).resolve(strict=True)
web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', root / 'frontend/dist')).resolve(strict=True)
sys.path.insert(0, str(backend))
import httpx
from newsrs import model_catalog, model_downloads, models_api
from newsrs.local_ui import mount_web
from newsrs.main import app
from newsrs.migrate import upgrade_database
import uvicorn

upgrade_database(data / 'newsrs.sqlite3')
weights, vae = b'synthetic model contents', b'synthetic vae contents'
def item(original, content):
    return model_catalog.ModelFile(original.name, len(content), hashlib.sha256(content).hexdigest(), original.variant)
files = (item(model_catalog.FILES[0], weights), item(model_catalog.FILES[1], vae))
model_downloads.FILES = models_api.FILES = model_catalog.FILES = files
model_catalog.MODEL_IDS['yue2-3b-q8_0'] = files[0]
directory = data / 'models' / 'yue2-gguf' / model_catalog.REVISION
directory.mkdir(mode=0o700, parents=True)
directory.parent.chmod(0o700); directory.parent.parent.chmod(0o700)
for name, content in ((files[0].name + '.part', b'x' * len(weights)), (files[1].name, vae)):
    target = directory / name; target.write_bytes(content); target.chmod(0o600)
original = model_downloads.download_one
model_downloads.BUFFER = 8
fail_next_transfer = True


class InterruptedTransfer(httpx.SyncByteStream):
    def __iter__(self):
        yield weights[:8]
        raise OSError(errno.ENOSPC, 'synthetic capacity fault')


def synthetic_download(_client, directory_fd, spec, cancel, report):
    def handler(request):
        global fail_next_transfer
        if not str(request.url).endswith('/' + files[0].name): raise RuntimeError('Unexpected synthetic URL')
        if fail_next_transfer:
            fail_next_transfer = False
            return httpx.Response(200, stream=InterruptedTransfer())
        if request.headers.get('Range') == 'bytes=8-':
            return httpx.Response(206, content=weights[8:],
                                  headers={'Content-Range': f'bytes 8-{len(weights)-1}/{len(weights)}'})
        if 'Range' in request.headers:
            raise RuntimeError('Unexpected synthetic range')
        return httpx.Response(200, content=weights)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return original(client, directory_fd, spec, cancel, report)
model_downloads.download_one = synthetic_download
listener = socket.socket(); listener.bind(('127.0.0.1',0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin; mount_web(app, web)
print(origin, flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
