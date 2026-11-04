"""Serve disposable synthetic RSS data for the selection-rule browser probe."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import os
import socket
import sys

root = Path(__file__).resolve().parents[2]
if len(sys.argv) != 3 or sys.argv[1] != '--disposable-test-data':
    raise SystemExit('Expected --disposable-test-data and an empty directory.')
data = Path(sys.argv[2])
if not data.is_absolute() or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an absolute, existing and empty test directory.')
os.environ['NEWSRS_DATA_DIR'] = str(data)
sys.path.insert(0, str(root / 'backend'))
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from newsrs.rss_fetch import FeedResponse
from newsrs.agent_audio_api import app as agent_app, TOKENS
import newsrs.refresh
import uvicorn

upgrade_database(data / 'newsrs.sqlite3')
for variable in TOKENS.values():
    os.environ.pop(variable, None)
os.environ['NEWSRS_AGENT_NEWS_TOKEN'] = 'n' * 43
os.environ['NEWSRS_AGENT_NEWS_WRITE_TOKEN'] = 'w' * 43
app.mount('/__test-agent', agent_app)
def fetch(url, **_):
    now = format_datetime(datetime.now(timezone.utc) - timedelta(minutes=1))
    xml = f'<rss><channel><item><guid>synthetic</guid><title>Česko a vítr</title><pubDate>{now}</pubDate></item></channel></rss>'
    return FeedResponse(200, xml.encode(), None, None, url)
newsrs.refresh.fetch_feed = fetch
listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin
mount_web(app, root / 'frontend/dist')
print(origin, flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
