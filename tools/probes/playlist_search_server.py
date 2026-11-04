"""Serve a large synthetic music library for the disposable playlist browser test."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile

root=Path(__file__).resolve().parents[2]
backend=Path(os.environ.get('NEWSRS_TEST_BACKEND_ROOT',str(root/'backend'))).resolve(strict=True)
web=Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',str(root/'frontend/dist'))).resolve(strict=True)
if len(sys.argv)!=3 or sys.argv[1] not in ('--disposable-test-data','--seed-only'):
    raise SystemExit('Expected disposable data directory.')
seed_only=sys.argv[1]=='--seed-only'
data=Path(sys.argv[2]).resolve(strict=True)
valid_name=(data.parent.name.startswith('newsrs-flatpak-bundle-') and data.name=='newsrs-data') if seed_only else data.name.startswith('newsrs-playlist-search-')
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not valid_name or not data.is_dir() or any(data.iterdir()):
    raise SystemExit('Expected an empty temporary playlist fixture.')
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
    result=client.post('/api/v1/lyrics',json={'article_id':article['id'],'article_revision_id':article['current_revision_id'],
        'title':'Fiktivní 100%_MĚSTO','body':'Fiktivní text'})
    if result.status_code!=201:raise RuntimeError('Synthetic lyric creation failed.')
    lyric=result.json();response=client.post(f"/api/v1/lyrics/{lyric['id']}/approval",json={'expected_revision_id':lyric['current']['id']})
    if response.status_code!=200:raise RuntimeError('Synthetic lyric approval failed.')
    lyric=response.json()
    special=JobSpec(lyric['current']['id'],'yue2','model',10,42)
    target=make_track(data,queue,special,'synthetic-playlist-target')
    def approve(identifier):
        response=client.post(f'/api/v1/tracks/{identifier}/decisions',json={'decision':'approved','expected_sequence':0})
        if response.status_code!=201:raise RuntimeError('Synthetic track approval failed.')
    approve(target)
    for i in range(101):approve(make_track(data,queue,spec,f'synthetic-approved-{i}'))
    for i in range(105):make_track(data,queue,spec,f'synthetic-draft-{i}')
    # These newer approved records must not consume the first page of
    # actually addable tracks when their files are unavailable.
    for i in range(101):
        identifier=make_track(data,queue,spec,f'synthetic-missing-{i}')
        approve(identifier)
        (data/'music-artifacts'/f'{identifier}.wav').unlink()
    first=client.get('/api/v1/tracks?status=approved&limit=100').json()
    if len(first)!=100 or any(x['id']==target or x['status']!='approved' for x in first):
        raise RuntimeError('Synthetic playlist page has unexpected contents.')
    if seed_only:
        print(json.dumps({'track_id':target}),flush=True)
    else:
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
        origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
        app.state.desktop_origin=origin;mount_web(app,web)
        print(json.dumps({'url':origin,'track_id':target}),flush=True)
        uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:
    client.close();engine.dispose();patch.undo()
