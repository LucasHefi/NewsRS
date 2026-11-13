"""Serve a synthetic cleanup request from disposable data only."""
import json,os,socket,sys,tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-cleanup-browser-') or any(data.iterdir()):raise SystemExit('Expected empty temporary directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_agent_backup_cleanup_core import setup
from sqlalchemy.orm import Session
from newsrs import agent_backup_cleanup as core
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();engine,folder,proposal=setup(data,patch)
with Session(engine) as session:core.submit(proposal,session)
listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
print(json.dumps({'url':origin,'request_id':proposal.request_id,'name':proposal.name}),flush=True)
try:uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:engine.dispose();patch.undo()
