"""Serve a private synthetic plugin and a pending agent request."""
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
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-plugin-agent-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_plugin_registry import copy_plugin
from newsrs import agent_plugin_journal as journal
from newsrs.agent_hls_status import _dataset_tag
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,_,_,client,*_=fixture_queue(data,patch)
try:
    os.environ.pop('NEWSRS_TEXT_PLUGIN_MANIFEST',None);os.environ.pop('NEWSRS_TEXT_PLUGIN_MANIFESTS',None)
    manifest=copy_plugin(data);info=journal.inspect(str(manifest))
    request=journal.Proposal(request_id=str(uuid4()),action='add',plugin_id=info['plugin_id'],path=str(manifest),version=info['version'],manifest_sha256=info['manifest_sha256'],enabled=None,expected_revision=None,expected_policy_revision=0)
    journal.propose(request)
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
    print(json.dumps({'url':origin,'request_id':request.request_id,'plugin_id':info['plugin_id'],'tag':_dataset_tag()}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:client.close();engine.dispose();patch.undo()
