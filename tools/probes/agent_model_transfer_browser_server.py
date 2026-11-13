"""Serve one synthetic model-transfer request without network or model data."""
import json
from pathlib import Path
import socket
import sys
import tempfile
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable test data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-model-agent-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from sqlalchemy.orm import Session
from test_job_queue import fixture_queue
from newsrs import agent_model_transfer_journal as journal,model_catalog,model_downloads
from newsrs.models import ModelLicenseAcknowledgment
from newsrs.agent_hls_status import _dataset_tag
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
class FakeManager:
    def __init__(self):self.value={'request_id':None,'state':'idle','running':False,'operation':None,'model':None}
    def start(self,operation,model,*,request_id):self.value={'request_id':request_id,'state':'downloading','running':True,'operation':operation,'model':model}
    def agent_status(self):return dict(self.value)
    def cancel_agent(self,request_id,operation,model):return (self.value['request_id'],self.value['operation'],self.value['model'])==(request_id,operation,model)
patch=MonkeyPatch();_,engine,_,_,client,*_=fixture_queue(data,patch)
try:
    model_downloads.manager=FakeManager()
    with Session(engine) as session:
        session.add(ModelLicenseAcknowledgment(repository=model_catalog.REPOSITORY,revision=model_catalog.REVISION,license_id='cc-by-nc-4.0',license_url=model_catalog.LICENSE_URL));session.commit()
    files=model_catalog.files_for_model('yue2-3b-q8_0')
    request=journal.Proposal(request_id=str(uuid4()),operation='download',model='yue2-3b-q8_0',repository_revision=model_catalog.REVISION,model_sha256=files[0].sha256,total_bytes=sum(x.size for x in files),expected_policy_revision=0)
    with Session(engine) as session:journal.propose(request,session)
    listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
    origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
    print(json.dumps({'url':origin,'request_id':request.request_id,'tag':_dataset_tag()}),flush=True)
    uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:client.close();engine.dispose();patch.undo()
