"""Serve a private test dataset with one pending agent selection request."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from uuid import uuid4

root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable test data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-dataset-agent-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from newsrs.backup_bundle import create_backup,restore_backup
from newsrs import agent_dataset_journal as journal
from newsrs.agent_hls_status import _dataset_tag
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,_,_,client,*_=fixture_queue(data,patch)
try:
    path=data/'fixture.zip';create_backup(data,path)
    restores=data/'restores';restores.mkdir(mode=0o700);target=str(uuid4());restore_backup(path,restores/target)
    os.environ['NEWSRS_BASE_DATA_DIR']=str(data);os.environ['NEWSRS_DATASET_SWITCH_LAUNCHER']='1'
    request=journal.Proposal(request_id=str(uuid4()),target=target,expected_active='',expected_next='',expected_revision=None,expected_policy_revision=0)
    journal.propose(request)
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
    print(json.dumps({'url':origin,'request_id':request.request_id,'target':target,'tag':_dataset_tag()}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:client.close();engine.dispose();patch.undo()
