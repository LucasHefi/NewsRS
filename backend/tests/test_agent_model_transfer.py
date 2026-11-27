import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
import zipfile

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from sqlalchemy.orm import Session
from newsrs import agent_model_transfer_journal as journal,model_catalog,model_downloads
from newsrs.main import app
from newsrs.models import ModelLicenseAcknowledgment
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='P'*43
DOWNLOAD='Q'*43
IMPORT='R'*43
CANCEL='S'*43

def setup(tmp_path,monkeypatch,ack=True):
    _,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    for name,token in [('MODEL_TRANSFER_READ',READ),('MODEL_DOWNLOAD',DOWNLOAD),('MODEL_IMPORT',IMPORT),('MODEL_TRANSFER_CANCEL',CANCEL)]:monkeypatch.setenv('NEWSRS_AGENT_'+name+'_TOKEN',token)
    if ack:
        with Session(engine) as session:
            session.add(ModelLicenseAcknowledgment(repository=model_catalog.REPOSITORY,revision=model_catalog.REVISION,license_id='cc-by-nc-4.0',license_url=model_catalog.LICENSE_URL));session.commit()
    ui=TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
    return engine,ui,client()

def proposal(operation='import'):
    model='yue2-3b-q8_0';files=model_catalog.files_for_model(model)
    return journal.Proposal(request_id=str(uuid4()),operation=operation,model=model,repository_revision=model_catalog.REVISION,
        model_sha256=files[0].sha256,total_bytes=sum(x.size for x in files),expected_policy_revision=0)

class FakeManager:
    def __init__(self):self.state={'request_id':None,'state':'idle','running':False,'operation':None,'model':None};self.starts=0
    def start(self,operation,model,*,request_id):
        self.starts+=1;self.state={'request_id':request_id,'state':'copying' if operation=='import' else 'downloading','running':True,'operation':operation,'model':model}
    def agent_status(self):return dict(self.state)
    def cancel_agent(self,request_id,operation,model):
        if (self.state['request_id'],self.state['operation'],self.state['model'])!=(request_id,operation,model) or not self.state['running']:return False
        self.state.update(state='cancelled',running=False);return True

def test_review_observation_replay_and_unknown_after_restart(tmp_path,monkeypatch):
    engine,ui,_=setup(tmp_path,monkeypatch);manager=FakeManager();monkeypatch.setattr(model_downloads,'manager',manager)
    data=proposal()
    try:
        with Session(engine) as session:assert journal.propose(data,session).status=='pending'
        with Session(engine) as session:
            with pytest.raises(journal.JournalError):journal.execute(data.request_id,session)
        assert manager.starts==0
        with Session(engine) as session:assert journal.approve(data.request_id,session).status=='approved'
        with Session(engine) as session:assert journal.execute(data.request_id,session).status=='running'
        assert journal.get(data.request_id).status=='running'
        manager.state.update(state='complete',running=False)
        result=journal.get(data.request_id);assert result.status=='completed'
        with Session(engine) as session:assert journal.execute(data.request_id,session)==result
        assert manager.starts==1
        other=proposal('download')
        with Session(engine) as session:journal.propose(other,session)
        with Session(engine) as session:journal.approve(other.request_id,session)
        with Session(engine) as session:assert journal.execute(other.request_id,session).status=='running'
        manager.state.update(request_id=None,state='idle',running=False,operation=None,model=None)
        assert journal.get(other.request_id).status=='uncertain'
        with Session(engine) as session:assert journal.execute(other.request_id,session).status=='uncertain'
        assert manager.starts==2
    finally:ui.close();engine.dispose()

def test_license_and_pins_are_rechecked_before_approval_and_start(tmp_path,monkeypatch):
    engine,ui,_=setup(tmp_path,monkeypatch,ack=False);data=proposal()
    try:
        with Session(engine) as session:
            with pytest.raises(journal.JournalError):journal.propose(data,session)
        with Session(engine) as session:
            session.add(ModelLicenseAcknowledgment(repository=model_catalog.REPOSITORY,revision=model_catalog.REVISION,license_id='cc-by-nc-4.0',license_url=model_catalog.LICENSE_URL));session.commit()
        with Session(engine) as session:journal.propose(data,session)
        journal.set_policy('direct',0)
        with Session(engine) as session:
            with pytest.raises(journal.JournalError):journal.execute(data.request_id,session)
        bad=data.model_copy(update={'request_id':str(uuid4()),'expected_policy_revision':1,'model_sha256':'0'*64})
        with Session(engine) as session:
            with pytest.raises(journal.JournalError):journal.propose(bad,session)
    finally:ui.close();engine.dispose()

def test_real_manager_imports_synthetic_file_and_reports_completion(tmp_path,monkeypatch):
    from test_model_downloads import item
    engine,ui,_=setup(tmp_path,monkeypatch);synthetic=b'synthetic local model file';spec=item(synthetic)
    source=tmp_path/'synthetic-home'/'.local/share/localhost-recording-studio/models/yue2-3b/gguf';source.mkdir(parents=True)
    (source/spec.name).write_bytes(synthetic)
    monkeypatch.setattr(Path,'home',classmethod(lambda cls:tmp_path/'synthetic-home'))
    monkeypatch.setattr(model_downloads,'FILES',(spec,))
    manager=model_downloads.DownloadManager();monkeypatch.setattr(model_downloads,'manager',manager)
    data=proposal('import')
    try:
        with Session(engine) as session:journal.propose(data,session)
        with Session(engine) as session:journal.approve(data.request_id,session)
        with Session(engine) as session:started=journal.execute(data.request_id,session)
        assert started.status in ('running','completed')
        manager._thread.join(10);assert not manager._thread.is_alive()
        assert journal.get(data.request_id).status=='completed'
        assert (tmp_path/'models/yue2-gguf'/model_downloads.REVISION/spec.name).read_bytes()==synthetic
    finally:ui.close();engine.dispose()

def test_transfer_journal_is_excluded_from_backup(tmp_path,monkeypatch):
    from newsrs.backup_bundle import create_backup,restore_backup
    engine,ui,_=setup(tmp_path,monkeypatch);data=proposal()
    try:
        with Session(engine) as session:journal.propose(data,session)
        archive=tmp_path/'test-backup.zip';create_backup(tmp_path,archive)
        with zipfile.ZipFile(archive) as source:assert journal.NAME not in source.namelist()
        restore_backup(archive,tmp_path/'restored-test')
        assert not (tmp_path/'restored-test'/journal.NAME).exists()
        assert journal.get(data.request_id).status=='pending'
    finally:ui.close();engine.dispose()

def test_real_mcp_transfer_scopes_and_recoverable_simulated_manager(tmp_path,monkeypatch):
    engine,ui,api=setup(tmp_path,monkeypatch)
    assert api.get('/api/v1/model-transfers/context',headers=auth(DOWNLOAD)).status_code==403
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='''from newsrs import model_downloads
class Fake:
 def __init__(self):self.data={'request_id':None,'state':'idle','running':False,'operation':None,'model':None}
 def start(self,operation,model,*,request_id):self.data={'request_id':request_id,'state':'downloading' if operation=='download' else 'complete','running':operation=='download','operation':operation,'model':model}
 def agent_status(self):return dict(self.data)
 def cancel_agent(self,request_id,operation,model):
  if (self.data['request_id'],self.data['operation'],self.data['model'])!=(request_id,operation,model) or not self.data['running']:return False
  self.data.update(state='cancelled',running=False);return True
model_downloads.manager=Fake()
from newsrs.main import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    # Close the client only after the endpoint has committed, while withholding
    # its reply. A bare sendall followed by close can race request delivery and
    # leave an approved request that was never executed.
    flag = tmp_path / 'transfer-endpoint-committed'
    env['NEWSRS_TEST_TRANSFER_FLAG'] = str(flag)
    agent_bootstrap = '''import asyncio,os
from pathlib import Path
from newsrs.agent_audio_api import app
@app.middleware('http')
async def delay_reply(request,call_next):
 response=await call_next(request)
 if request.method=='POST' and request.url.path.endswith(('/execute-import','/cancel')) and response.status_code==200:
  Path(os.environ['NEWSRS_TEST_TRANSFER_FLAG']).write_text('committed')
  await asyncio.sleep(2)
 return response
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),
               subprocess.Popen([sys.executable,'-c',agent_bootstrap,str(agent_port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/model-transfers/context',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_MODEL_TRANSFER_READ_TOKEN':READ,'NEWSRS_AGENT_MODEL_DOWNLOAD_TOKEN':DOWNLOAD,'NEWSRS_AGENT_MODEL_IMPORT_TOKEN':IMPORT,'NEWSRS_AGENT_MODEL_TRANSFER_CANCEL_TOKEN':CANCEL,'NEWSRS_MCP_ALLOWED_SCOPES':'MODEL_TRANSFER_READ,MODEL_DOWNLOAD,MODEL_IMPORT,MODEL_TRANSFER_CANCEL'})
        async def scenario():
            async with Client(options) as mcp:
                context=await mcp.call_tool('get_model_transfer_context',{});assert not context.is_error and context.structured_content['license_acknowledged']
                for operation in ('download','import'):
                    data=proposal(operation).model_dump();request=await mcp.call_tool('request_model_'+operation,{'request':data})
                    assert not request.is_error and request.structured_content['status']=='pending',request
                    assert (await mcp.call_tool('execute_model_'+operation,{'request_id':data['request_id']})).is_error
                    approved=ui.post('/api/v1/agent-model-transfer/requests/'+data['request_id']+'/accept');assert approved.status_code==200
                    wrong='import' if operation=='download' else 'download'
                    assert (await mcp.call_tool('execute_model_'+wrong,{'request_id':data['request_id']})).is_error
                    if operation=='import':
                        body=b'{}';flag.unlink(missing_ok=True)
                        with socket.create_connection(('127.0.0.1',agent_port),timeout=2) as connection:
                            headers=(f'POST /api/v1/model-transfers/{data["request_id"]}/execute-import HTTP/1.1\r\nHost: 127.0.0.1:{agent_port}\r\nAuthorization: Bearer {IMPORT}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode();connection.sendall(headers+body)
                            for _ in range(200):
                                if flag.exists():break
                                time.sleep(.05)
                            else:raise AssertionError('Import did not commit before disconnect')
                        for _ in range(200):
                            done=await mcp.call_tool('get_model_transfer_request',{'request_id':data['request_id']})
                            if not done.is_error and done.structured_content['status'] in ('completed','failed','cancelled','uncertain'):break
                            await asyncio.sleep(.05)
                    else:
                        started=await mcp.call_tool('execute_model_'+operation,{'request_id':data['request_id']})
                        assert not started.is_error and started.structured_content['status']=='running'
                        assert api.post('/api/v1/model-transfers/'+data['request_id']+'/cancel',headers=auth(DOWNLOAD)).status_code==403
                        body=b'{}';flag.unlink(missing_ok=True)
                        with socket.create_connection(('127.0.0.1',agent_port),timeout=2) as connection:
                            headers=(f'POST /api/v1/model-transfers/{data["request_id"]}/cancel HTTP/1.1\r\nHost: 127.0.0.1:{agent_port}\r\nAuthorization: Bearer {CANCEL}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode();connection.sendall(headers+body)
                            for _ in range(200):
                                if flag.exists():break
                                time.sleep(.05)
                            else:raise AssertionError('Cancellation did not commit before disconnect')
                        for _ in range(200):
                            done=await mcp.call_tool('get_model_transfer_request',{'request_id':data['request_id']})
                            if not done.is_error and done.structured_content['status']=='cancelled':break
                            await asyncio.sleep(.05)
                        assert done.structured_content['cancel_requested']
                        assert (await mcp.call_tool('cancel_model_transfer',{'request_id':data['request_id']})).structured_content==done.structured_content
                    assert not done.is_error and done.structured_content['status']==('completed' if operation=='import' else 'cancelled'),done
                    assert (await mcp.call_tool('get_model_transfer_request',{'request_id':data['request_id']})).structured_content==done.structured_content
                    assert (await mcp.call_tool('execute_model_'+operation,{'request_id':data['request_id']})).structured_content==done.structured_content
        asyncio.run(scenario())
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
        ui.close();engine.dispose()

def test_real_mcp_with_real_manager_imports_synthetic_file(tmp_path,monkeypatch):
    engine,ui,_=setup(tmp_path,monkeypatch);content=b'synthetic model transfer through real manager'
    home=tmp_path/'synthetic-home';source=home/'.local/share/localhost-recording-studio/models/yue2-3b/gguf';source.mkdir(parents=True)
    (source/'synthetic.gguf').write_bytes(content)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));ui_port=sock.getsockname()[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT',str(ui_port))
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    bootstrap='''from pathlib import Path
from newsrs import model_downloads,model_catalog
import sys,uvicorn
Path.home=classmethod(lambda cls:Path(sys.argv[2]))
model_downloads.FILES=(model_catalog.ModelFile('synthetic.gguf',int(sys.argv[3]),sys.argv[4],'Q8_0'),)
from newsrs.main import app
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    processes=[subprocess.Popen([sys.executable,'-c',bootstrap,str(ui_port),str(home),str(len(content)),sha256(content).hexdigest()],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL),
               subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)]
    try:
        for port,url,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/model-transfers/context',auth(READ))]:
            for _ in range(200):
                if any(p.poll() is not None for p in processes):raise AssertionError('service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}'+url,headers=headers),timeout=2):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('service unavailable')
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_MODEL_TRANSFER_READ_TOKEN':READ,'NEWSRS_AGENT_MODEL_IMPORT_TOKEN':IMPORT,'NEWSRS_MCP_ALLOWED_SCOPES':'MODEL_TRANSFER_READ,MODEL_IMPORT'})
        async def scenario():
            async with Client(options) as mcp:
                data=proposal('import').model_dump();requested=await mcp.call_tool('request_model_import',{'request':data})
                assert not requested.is_error and requested.structured_content['status']=='pending'
                assert ui.post('/api/v1/agent-model-transfer/requests/'+data['request_id']+'/accept').status_code==200
                started=await mcp.call_tool('execute_model_import',{'request_id':data['request_id']})
                assert not started.is_error and started.structured_content['status'] in ('running','completed'),started
                for _ in range(200):
                    result=await mcp.call_tool('get_model_transfer_request',{'request_id':data['request_id']})
                    if not result.is_error and result.structured_content['status'] not in ('starting','running'):break
                    await asyncio.sleep(.05)
                assert not result.is_error and result.structured_content['status']=='completed',result
        asyncio.run(scenario())
        assert (tmp_path/'models/yue2-gguf'/model_catalog.REVISION/'synthetic.gguf').read_bytes()==content
    finally:
        for process in processes:process.terminate()
        for process in processes:process.wait(timeout=10)
        ui.close();engine.dispose()


def test_cancel_is_recoverable_and_never_signals_a_replacement(tmp_path,monkeypatch):
    engine,ui,_=setup(tmp_path,monkeypatch);manager=FakeManager();monkeypatch.setattr(model_downloads,'manager',manager)
    data=proposal()
    try:
        with Session(engine) as session:journal.propose(data,session)
        with pytest.raises(journal.JournalError):journal.cancel(data.request_id)
        with Session(engine) as session:journal.approve(data.request_id,session)
        with Session(engine) as session:journal.execute(data.request_id,session)
        # Simulate an interruption after recording the intent but before signaling.
        manager.cancel_agent=lambda *args:False
        result=journal.cancel(data.request_id)
        assert result.status=='running' and result.cancel_requested
        assert journal.get(data.request_id).cancel_requested
        # Another transfer replacing the manager identity must not be signaled.
        replacement=FakeManager();replacement.start('download',data.model,request_id=str(uuid4()))
        monkeypatch.setattr(model_downloads,'manager',replacement)
        result=journal.cancel(data.request_id)
        assert result.status=='uncertain' and result.cancel_requested
        assert replacement.state['running'] and replacement.state['state']=='downloading'
        assert journal.cancel(data.request_id)==result
    finally:ui.close();engine.dispose()


def test_manager_cancellation_checks_identity_under_lock():
    class Live:
        def is_alive(self):return True
    manager=model_downloads.DownloadManager();manager._thread=Live()
    manager._agent_request=str(uuid4());manager._operation='import';manager._model='yue2-3b-q8_0'
    assert not manager.cancel_agent(str(uuid4()),'import',manager._model)
    assert not manager.cancel_agent(manager._agent_request,'download',manager._model)
    assert not manager._cancel.is_set()
    assert manager.cancel_agent(manager._agent_request,'import',manager._model)
    assert manager._cancel.is_set()


def test_real_manager_cooperatively_stops_synthetic_import(tmp_path,monkeypatch):
    from threading import Event
    from test_model_downloads import item
    engine,ui,_=setup(tmp_path,monkeypatch);entered=Event();spec=item(b'synthetic')
    monkeypatch.setattr(model_downloads,'FILES',(spec,))
    def waiting_import(directory,source,file,cancel,report):
        entered.set()
        if cancel.wait(10):raise model_downloads.DownloadCancelled()
        raise AssertionError('Cancellation was not signaled')
    monkeypatch.setattr(model_downloads,'import_one',waiting_import)
    manager=model_downloads.DownloadManager();monkeypatch.setattr(model_downloads,'manager',manager);data=proposal()
    try:
        with Session(engine) as session:journal.propose(data,session)
        with Session(engine) as session:journal.approve(data.request_id,session)
        with Session(engine) as session:assert journal.execute(data.request_id,session).status=='running'
        assert entered.wait(5)
        result=journal.cancel(data.request_id)
        assert result.cancel_requested and result.status in ('running','cancelled')
        manager._thread.join(10);assert not manager._thread.is_alive()
        result=journal.get(data.request_id)
        assert result.status=='cancelled' and result.cancel_requested
        assert journal.cancel(data.request_id)==result
    finally:manager.close();ui.close();engine.dispose()
