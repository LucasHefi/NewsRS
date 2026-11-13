"""A real MCP client resumes and verifies an uploaded disposable backup."""
import asyncio,base64,os,socket,subprocess,sys,time
from hashlib import sha256
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs.backup_bundle import create_backup
from test_agent_audio_api import auth
from test_agent_backup_catalog import seed

READ='B'*43;WRITE='U'*43;VERIFY='F'*43;RESTORE='R'*43

def test_real_mcp_resumes_uploaded_backup_then_verifies_and_restores(tmp_path,monkeypatch):
    engine,_,_,directory,_=seed(tmp_path,monkeypatch,0)
    source=tmp_path/'source.zip';create_backup(tmp_path,source);data=source.read_bytes();digest=sha256(data).hexdigest();identity=str(uuid4());flag=tmp_path/'committed'
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    bootstrap='''import os,sys,time
from pathlib import Path
from newsrs import agent_backup_upload as upload
original=upload.put
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 marker=Path(os.environ['NEWSRS_TEST_FLAG'])
 if not marker.exists():marker.write_text('committed');time.sleep(2)
 return result
upload.put=delayed
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_BACKUP_CATALOG_TOKEN=READ,NEWSRS_AGENT_BACKUP_UPLOAD_WRITE_TOKEN=WRITE,NEWSRS_AGENT_BACKUP_VERIFY_TOKEN=VERIFY,NEWSRS_AGENT_BACKUP_RESTORE_TOKEN=RESTORE,NEWSRS_TEST_FLAG=str(flag))
    process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/backup-uploads',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        mcp_env={k:v for k,v in env.items() if k.startswith('NEWSRS_AGENT_')};mcp_env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_AUDIO_PORT=str(port),NEWSRS_MCP_ALLOWED_SCOPES='BACKUP_CATALOG,BACKUP_UPLOAD_WRITE,BACKUP_VERIFY,BACKUP_RESTORE')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
        async def exercise():
            async with Client(params) as mcp:
                proposed={'id':identity,'size_bytes':len(data),'sha256':digest}
                started=await mcp.call_tool('begin_backup_upload',{'data':proposed});assert not started.is_error and started.structured_content['status']=='receiving'
                first=data[:min(32768,len(data))]
                chunk=lambda offset,raw:{'offset':offset,'base64':base64.b64encode(raw).decode(),'sha256':sha256(raw).hexdigest()}
                pending=asyncio.create_task(mcp.call_tool('put_backup_upload_part',{'upload_id':identity,'data':chunk(0,first)}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Part was not committed')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                status=await mcp.call_tool('get_backup_upload',{'upload_id':identity});assert not status.is_error and status.structured_content['received_bytes']==len(first)
                replay=await mcp.call_tool('put_backup_upload_part',{'upload_id':identity,'data':chunk(0,first)});assert not replay.is_error and replay.structured_content['received_bytes']==len(first)
                for offset in range(len(first),len(data),256*1024):
                    result=await mcp.call_tool('put_backup_upload_part',{'upload_id':identity,'data':chunk(offset,data[offset:offset+256*1024])});assert not result.is_error,result
                done=await mcp.call_tool('complete_backup_upload',{'upload_id':identity});assert not done.is_error and done.structured_content['status']=='completed'
                repeat=await mcp.call_tool('complete_backup_upload',{'upload_id':identity});assert repeat.structured_content==done.structured_content
                evidence=await mcp.call_tool('get_backup_upload_evidence',{'upload_id':identity})
                assert not evidence.is_error and evidence.structured_content['state']=='observed'
                assert evidence.structured_content['staging']['state']=='missing' and evidence.structured_content['archive']['state']=='matches_identity'
                context=await mcp.call_tool('get_backup_verify_context',{'backup_id':identity});assert not context.is_error,context
                verify_id=str(uuid4());checked=await mcp.call_tool('verify_backup',{'request':{'request_id':verify_id,'backup_id':identity,'file_version':context.structured_content['file_version']}})
                assert not checked.is_error and checked.structured_content['status']=='verified' and checked.structured_content['sha256']==digest
                restored_id=str(uuid4());restored=await mcp.call_tool('restore_backup',{'request':{'request_id':restored_id,'verification_id':verify_id}})
                assert not restored.is_error and restored.structured_content['status']=='completed',restored
                assert (tmp_path/'restores'/restored_id/'newsrs.sqlite3').exists()
                cancelled_id=str(uuid4())
                other={'id':cancelled_id,'size_bytes':len(data),'sha256':digest}
                assert not (await mcp.call_tool('begin_backup_upload',{'data':other})).is_error
                assert not (await mcp.call_tool('put_backup_upload_part',{'upload_id':cancelled_id,'data':chunk(0,first)})).is_error
                cancelled=await mcp.call_tool('cancel_backup_upload',{'upload_id':cancelled_id})
                assert not cancelled.is_error and cancelled.structured_content['status']=='cancelled'
                assert (await mcp.call_tool('get_backup_upload',{'upload_id':cancelled_id})).structured_content['status']=='cancelled'
                assert not (directory/(cancelled_id+'.zip')).exists()
        asyncio.run(exercise());assert (directory/(identity+'.zip')).read_bytes()==data
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert all(token not in out+err for token in (READ,WRITE,VERIFY,RESTORE))

def test_mcp_rejects_response_that_does_not_confirm_uploaded_part():
    import json
    from datetime import datetime,timezone
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from threading import Thread
    identity=str(uuid4());stamp=datetime.now(timezone.utc).isoformat()
    class Handler(BaseHTTPRequestHandler):
        def do_PUT(self):
            self.rfile.read(int(self.headers['Content-Length']))
            raw=json.dumps({'id':identity,'size_bytes':3,'sha256':sha256(b'abc').hexdigest(),'received_bytes':0,'status':'receiving','created_at':stamp,'updated_at':stamp}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(server.server_port),'NEWSRS_AGENT_BACKUP_UPLOAD_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_UPLOAD_WRITE'})
    async def exercise():
        async with Client(params) as mcp:
            result=await mcp.call_tool('put_backup_upload_part',{'upload_id':identity,'data':{'offset':0,'base64':base64.b64encode(b'abc').decode(),'sha256':sha256(b'abc').hexdigest()}})
            assert result.is_error
    try:asyncio.run(exercise())
    finally:server.shutdown();server.server_close();thread.join(timeout=5)

def test_mcp_rejects_stale_future_and_wrong_upload_evidence():
    import json
    from datetime import datetime,timedelta,timezone
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from threading import Thread
    identity=str(uuid4());now=datetime.now(timezone.utc);stamp=now.isoformat();replies=[]
    receipt={'id':identity,'size_bytes':3,'sha256':sha256(b'abc').hexdigest(),'received_bytes':3,'status':'completed','created_at':stamp,'updated_at':stamp}
    missing={'state':'missing','size_bytes':None,'links':None}
    archive={'state':'matches_identity','size_bytes':3,'links':1}
    def response(checked_at,**overrides):
        return {'receipt':{**receipt,**overrides},'state':'observed','checked_at':checked_at.isoformat(),'staging':missing,'archive':archive}
    replies.extend([response(now-timedelta(seconds=60)),response(now+timedelta(seconds=60)),response(now,id=str(uuid4())),response(now)])
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            raw=json.dumps(replies.pop(0)).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    backend=Path(__file__).resolve().parents[1]
    params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(server.server_port),'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_CATALOG'})
    async def exercise():
        async with Client(params) as mcp:
            for _ in range(3):
                result=await mcp.call_tool('get_backup_upload_evidence',{'upload_id':identity});assert result.is_error
            result=await mcp.call_tool('get_backup_upload_evidence',{'upload_id':identity})
            assert not result.is_error and result.structured_content['archive']==archive
    try:asyncio.run(exercise())
    finally:server.shutdown();server.server_close();thread.join(timeout=5)
