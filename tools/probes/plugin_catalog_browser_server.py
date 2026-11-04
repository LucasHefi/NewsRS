"""Serve only synthetic data and caller-provided disposable plugin copies."""
from pathlib import Path
import json
import os
import socket
import sys
from unittest.mock import patch

root=Path(__file__).resolve().parents[2]
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
if len(sys.argv)!=4 or sys.argv[1]!='--disposable-test-data': raise SystemExit('Expected a new empty data directory and plugin directory.')
data=Path(sys.argv[2]); plugins=Path(sys.argv[3])
if (not data.is_absolute() or not data.is_dir() or any(data.iterdir()) or not plugins.is_absolute() or not plugins.is_dir()
        or not data.resolve().is_relative_to(Path('/tmp').resolve()) or not data.parent.name.startswith('newsrs-plugin-ui-')
        or plugins.parent.resolve() != data.parent.resolve()): raise SystemExit('Invalid temporary data.')
paths=[str((plugins/name/'manifest.json').resolve(strict=True)) for name in ('text-template','text-summary')]
os.environ['NEWSRS_DATA_DIR']=str(data); os.environ.pop('NEWSRS_TEXT_PLUGIN_MANIFEST',None)
if os.environ.get('NEWSRS_TEST_MANUAL_PLUGIN_REGISTRY') == '1': os.environ.pop('NEWSRS_TEXT_PLUGIN_MANIFESTS',None)
else: os.environ['NEWSRS_TEXT_PLUGIN_MANIFESTS']=json.dumps(paths)
sys.path.insert(0,str(backend))
from newsrs.migrate import upgrade_database
from newsrs.main import app
from newsrs.local_ui import mount_web
from newsrs.rss_fetch import FeedResponse
from fastapi.testclient import TestClient
import uvicorn
upgrade_database(data/'newsrs.sqlite3')
with TestClient(app) as client:
    def expect(r,code=200):
        if r.status_code!=code: raise RuntimeError(f'Unexpected fixture status {r.status_code}')
        return r.json()
    feed=expect(client.post('/api/v1/feeds',json={'title':'Fiktivní zdroj','url':'https://example.org/rss'}),201)
    xml=b'<rss><channel><item><guid>1</guid><title>Fiktivni titulek</title><description>Fiktivni souhrn</description></item></channel></rss>'
    with patch('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml,None,None,url)):
        expect(client.post(f"/api/v1/feeds/{feed['id']}/refresh"))
    article=expect(client.get('/api/v1/articles'))[0]
    expect(client.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'selected'}))
    expect(client.post('/api/v1/prompts',json={'name':'Fiktivní prompt','instruction':'Napiš krátký text.'}),201)
listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
app.state.desktop_origin=origin;mount_web(app,web);print(origin,flush=True)
uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
