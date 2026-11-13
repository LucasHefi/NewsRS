"""Disposable set fixture; model verification is simulated, queue validation is real."""
from contextlib import nullcontext
import json
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
from uuid import uuid4

root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-music-set-') or any(data.iterdir()):raise SystemExit('Expected empty disposable folder')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn

patch=MonkeyPatch();_,engine,_,_,client,_,_,_,lyric=fixture_queue(data,patch)
try:
    prompt=client.post('/api/v1/prompts',json={'name':'Testovací prompt','instruction':'Testovací pokyn'}).json()
    style=client.post('/api/v1/music/styles',json={'id':str(uuid4()),'name':'Testovací styl','instruction':'ambient'}).json()
    result=client.post('/api/v1/creation-sets',json={'id':str(uuid4()),'name':'Testovací sada','prompt_revision_id':prompt['current']['id'],'style_revision_id':style['id'],'model':'yue2-3b-q8_0'})
    assert result.status_code==201,result.text
    item=result.json()
    patch.setenv('NEWSRS_MUSIC_WORKER_MODE','external')
    patch.setattr('newsrs.music_api.license_for_model',lambda *_:True)
    patch.setattr('newsrs.music_api.model_operation_lock',lambda *args,**kwargs:nullcontext())
    patch.setattr('newsrs.music_api.runtime_for_model',lambda model:SimpleNamespace(model_id=model))
    patch.setattr('newsrs.music_api.verified_runtime',lambda _:nullcontext())
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}'
    app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
    print(json.dumps({'url':origin,'set_id':item['set_id'],'style_id':style['style_id'],'lyric_id':lyric['id']}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:client.close();engine.dispose();patch.undo()
