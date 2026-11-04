"""Serve a synthetic, temporary music library for the browser search probe."""
import os
import json
from pathlib import Path
import socket
import sys
import tempfile

root=Path(__file__).resolve().parents[2]
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
if len(sys.argv)!=3 or sys.argv[1] not in ('--disposable-test-data','--seed-only'):raise SystemExit('Expected disposable data directory.')
seed_only=sys.argv[1]=='--seed-only'
data=Path(sys.argv[2]).resolve(strict=True)
valid_name=(data.parent.name.startswith('newsrs-flatpak-bundle-') and data.name=='newsrs-data') if seed_only else data.name.startswith('newsrs-track-search-')
if (not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not valid_name
        or not data.is_dir() or any(data.iterdir())):
    raise SystemExit('Expected an empty temporary search fixture.')
sys.path[:0]=[str(backend),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.job_queue import JobSpec
from newsrs.main import app
from newsrs.local_ui import mount_web
import newsrs
import uvicorn

if not Path(newsrs.__file__).resolve().is_relative_to(backend) or not (web/'index.html').is_file():
    raise SystemExit('Test backend or UI unavailable.')
patch=MonkeyPatch()
_,engine,queue,spec,client,_,article,_,_=fixture_queue(data,patch)
try:
    created=client.post('/api/v1/lyrics',json={'article_id':article['id'],'article_revision_id':article['current_revision_id'],
        'title':'Zvláštní skladba 100%_MĚSTO','body':'Fiktivní text'})
    if created.status_code!=201:raise RuntimeError('Synthetic lyric creation failed.')
    lyric=created.json()
    approved=client.post(f"/api/v1/lyrics/{lyric['id']}/approval",json={'expected_revision_id':lyric['current']['id']})
    if approved.status_code!=200:raise RuntimeError('Synthetic lyric approval failed.')
    lyric=approved.json()
    special=JobSpec(lyric['current']['id'],'yue2','model',10,42)
    target=make_track(data,queue,special,'synthetic-older-target')
    for i in range(23):make_track(data,queue,spec,f'synthetic-track-{i}')
    if any(item['id']==target for item in client.get('/api/v1/tracks?limit=20').json()):
        raise RuntimeError('Synthetic target was not older than the first page.')
    if seed_only:
        print(json.dumps({'job_id':target}),flush=True)
    else:
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
        origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
        app.state.desktop_origin=origin;mount_web(app,web)
        print(origin,flush=True)
        uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:
    client.close();engine.dispose();patch.undo()
