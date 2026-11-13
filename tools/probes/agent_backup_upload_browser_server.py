"""Serve a synthetic unfinished upload in disposable data only."""
import json,socket,sys,tempfile
from pathlib import Path
from hashlib import sha256
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-upload-browser-') or any(data.iterdir()):raise SystemExit('Expected empty temporary directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_agent_backup_upload_core import setup,part
from sqlalchemy.orm import Session
from newsrs import agent_backup_upload as core
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();engine,folder=setup(data,patch);payload=b'synthetic backup data';proposal=core.Proposal(id=str(uuid4()),size_bytes=len(payload),sha256=sha256(payload).hexdigest())
with Session(engine) as session:core.begin(session,proposal);core.put(session,proposal.id,part(0,payload[:5]))
listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
print(json.dumps({'url':origin,'id':proposal.id,'size':proposal.size_bytes}),flush=True)
try:uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:engine.dispose();patch.undo()
