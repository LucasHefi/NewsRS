"""Serve a synthetic pending model-terms request in disposable data."""
import json
from pathlib import Path
import socket
import sys
import tempfile
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable test data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-license-agent-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from sqlalchemy.orm import Session
from test_job_queue import fixture_queue
from newsrs import agent_model_license as licenses
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,_,_,client,*_=fixture_queue(data,patch)
try:
    request=licenses.Proposal(request_id=str(uuid4()),model_family='yue2',expected_revision=licenses.terms('yue2')['revision'])
    with Session(engine) as session:licenses.propose(request,session)
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
    print(json.dumps({'url':origin,'request_id':request.request_id}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:client.close();engine.dispose();patch.undo()
