"""Disposable fixture: create the work-link request through a real MCP client."""
import asyncio,json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-work-link-browser-') or any(data.iterdir()):raise SystemExit('Expected empty temporary directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_playlist import make_track
from sqlalchemy.orm import Session
from newsrs import agent_music_work_links as links
from newsrs.main import app
from newsrs.local_ui import mount_web
from mcp import Client
from mcp.client.stdio import StdioServerParameters
import uvicorn
patch=MonkeyPatch();_,engine,queue,spec,_,*_=fixture_queue(data,patch)
track=make_track(data,queue,spec,'synthetic-mcp-work-link');final=data/'music-artifacts'/f'{track}.wav';final.chmod(0o600);original=final.read_bytes()
work=final.with_name(f'.{track}.{uuid4()}.partial');os.link(final,work)
with Session(engine) as session:candidate=links.candidates(session).items[0]
request_id=str(uuid4());proposal={'request_id':request_id,'candidate_id':candidate.id,'job_id':track,'revision':candidate.revision,'size_bytes':candidate.size_bytes,'expected_policy_revision':0}
with socket.socket() as reservation:reservation.bind(('127.0.0.1',0));port=reservation.getsockname()[1]
backend=root/'backend';env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(data),NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN='O'*43,NEWSRS_AGENT_WORK_LINK_CLEANUP_WRITE_TOKEN='W'*43)
agent=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
try:
 for _ in range(150):
  if agent.poll() is not None:raise RuntimeError('Agent stopped')
  try:
   with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/work-link-cleanup/policy',headers={'Authorization':'Bearer '+'O'*43}),timeout=1):pass
   break
  except URLError:time.sleep(.05)
 else:raise RuntimeError('Agent unavailable')
 params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN':'O'*43,'NEWSRS_AGENT_WORK_LINK_CLEANUP_WRITE_TOKEN':'W'*43,'NEWSRS_MCP_ALLOWED_SCOPES':'ORPHAN_RESULTS_READ,WORK_LINK_CLEANUP_WRITE'})
 async def create():
  async with Client(params) as client:
   result=await client.call_tool('request_work_link_cleanup',{'data':proposal})
   if result.is_error or result.structured_content['status']!='pending':raise RuntimeError('MCP request failed')
 asyncio.run(create())
 @app.get('/api/v1/probe/work-link-result')
 def probe_result():
  async def lookup():
   async with Client(params) as client:
    result=await client.call_tool('get_work_link_cleanup',{'request_id':request_id})
    if result.is_error:raise RuntimeError('MCP lookup failed')
    return result.structured_content
  return {'receipt':asyncio.run(lookup()),'artifact_preserved':final.read_bytes()==original,'work_removed':not work.exists()}
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
 origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'url':origin,'agent_url':f'http://127.0.0.1:{port}','request_id':request_id,'job_id':track}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:
 if agent.poll() is None:agent.terminate();agent.wait(timeout=10)
 engine.dispose();patch.undo()
