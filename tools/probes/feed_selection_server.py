"""Serve disposable synthetic RSS data for the selection-rule browser probe."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import os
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
sys.path.insert(0, str(backend))
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from newsrs.rss_fetch import FeedResponse, FetchError
from newsrs.agent_audio_api import app as agent_app, TOKENS
import newsrs.refresh
import newsrs
import uvicorn
from fastapi import HTTPException
from sqlalchemy.orm import Session
from newsrs.db import create_sqlite_engine
from newsrs.feed_scheduler import run_one
from newsrs.alert_history import observe_once
from newsrs.models import Feed, utc_now

upgrade_database(data / 'newsrs.sqlite3')
if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web / 'index.html').is_file():
    raise SystemExit('Test backend or UI unavailable.')
for variable in TOKENS.values():
    os.environ.pop(variable, None)
os.environ['NEWSRS_AGENT_NEWS_TOKEN'] = 'n' * 43
os.environ['NEWSRS_AGENT_NEWS_WRITE_TOKEN'] = 'w' * 43
app.mount('/__test-agent', agent_app)
state = {'second': False, 'fail': False}
def fetch(url, **_):
    if state['fail']:
        raise FetchError('Fiktivní chyba zdroje.')
    now = format_datetime(datetime.now(timezone.utc) - timedelta(minutes=1))
    second = f'<item><guid>synthetic-2</guid><title>Česko a voda</title><pubDate>{now}</pubDate></item>' if state['second'] else ''
    xml = f'<rss><channel><item><guid>synthetic</guid><title>Česko a vítr</title><pubDate>{now}</pubDate></item>{second}</channel></rss>'
    return FeedResponse(200, xml.encode(), None, None, url)
newsrs.refresh.fetch_feed = fetch
@app.post('/__test/feed-failure/{enabled}')
def feed_failure(enabled: bool):
    state['fail'] = enabled
    return {'ok': True}
@app.post('/__test/add-many-feeds')
def add_many_feeds():
    engine = create_sqlite_engine(data / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            session.add_all([Feed(title=f'Zkušební zdroj {i:03}', url=f'https://example.org/paging/{i}') for i in range(55)])
            session.commit()
        return {'ok': True}
    finally:
        engine.dispose()
@app.post('/__test/observe-alerts')
def observe_alerts():
    return {'ok': observe_once()}
@app.post('/__test/scheduled/{feed_id}')
def scheduled(feed_id: str):
    engine = create_sqlite_engine(data / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            feed = session.get(Feed, feed_id)
            if feed is None: raise HTTPException(404)
            feed.refresh_interval_minutes = 5; feed.next_refresh_at = utc_now(); session.commit()
        state['second'] = True
        if not run_one(data / 'newsrs.sqlite3'): raise HTTPException(409)
        return {'ok': True}
    finally:
        engine.dispose()
listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
origin = f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin = origin
mount_web(app, web)
print(origin, flush=True)
uvicorn.Server(uvicorn.Config(app, log_level='warning', proxy_headers=False, access_log=False)).run(sockets=[listener])
