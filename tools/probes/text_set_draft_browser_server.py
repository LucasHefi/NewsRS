"""Disposable UI with a versioned synthetic prompt, style and set."""
import json,os,socket,sys,tempfile
from pathlib import Path
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-text-set-') or any(data.iterdir()):raise SystemExit('Expected empty disposable folder')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,_,_,client,_,_,_,lyric=fixture_queue(data,patch)
try:
    prompt=client.post('/api/v1/prompts',json={'name':'Syntetický prompt','instruction':'Původní pokyn'}).json()
    style=client.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'Syntetický styl','instruction':'ambient'}).json()
    response=client.post('/api/v1/creation-sets',json={'id':str(uuid4()),'name':'Syntetická sada','prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id'],'lyric_style':'Klidně','model':'yue2-3b-q8_0'})
    assert response.status_code==201,response.text
    item=response.json();listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,Path(os.environ.get('NEWSRS_TEST_WEB_ROOT',root/'frontend/dist')))
    print(json.dumps({'url':origin,'prompt_id':prompt['id'],'revision_id':prompt['current']['id'],'set_id':item['set_id'],'style_id':style['style_id'],'lyric_id':lyric['id'],'lyric_revision':lyric['current']['id']}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:client.close();engine.dispose();patch.undo()
