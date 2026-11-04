"""Serve only an empty, disposable database for an overview browser probe."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
backend = Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT', str(root / 'backend'))).resolve(strict=True)
web = Path(os.environ.get('NEWSRS_TEST_WEB_ROOT', str(root / 'frontend/dist'))).resolve(strict=True)
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected a disposable test directory.')
data = Path(sys.argv[2]).resolve(strict=True)
if (not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-overview-empty-')
        or not data.is_dir() or any(data.iterdir())):
    raise SystemExit('Expected an empty temporary test directory.')
os.environ['NEWSRS_DATA_DIR'] = str(data)
os.environ.pop('NEWSRS_TEXT_PLUGIN_MANIFEST', None)
os.environ.pop('NEWSRS_TEXT_PLUGIN_MANIFESTS', None)
sys.path.insert(0, str(backend))
import newsrs
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from newsrs.rss_fetch import FeedResponse
import newsrs.refresh
import uvicorn

if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web / 'index.html').is_file():
    raise SystemExit('Test backend or UI unavailable.')
upgrade_database(data / 'newsrs.sqlite3')
# The probe never accesses an external RSS server or user data.
newsrs.refresh.fetch_feed = lambda url, **kwargs: FeedResponse(200, b'<rss><channel><item><guid>overview-test</guid><title>Fiktivni zprava</title></item></channel></rss>', None, None, url)
listener = socket.socket()
listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin
mount_web(app, web)
print(json.dumps({'url': origin}), flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
