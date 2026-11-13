"""Disposable track review fixture with a real stdio MCP request."""
import asyncio,json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from uuid import uuid4
from urllib.error import URLError
from urllib.request import Request,urlopen
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-track-review-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_agent_tracks import setup,READ,WRITE
REVIEW='e'*43
from test_agent_audio_api import auth
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,queue,ui,agent,track,_,_=setup(data,patch)
patch.setenv('NEWSRS_AGENT_TRACKS_REVIEW_TOKEN',REVIEW)
try:
 assert ui.put('/api/v1/agent-reviews/settings',json={'track_decisions':'review','expected_revision':0}).status_code==200
 context=agent.get(f'/api/v1/tracks/{track}/decision-context',headers=auth(READ)).json()
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
 env=os.environ.copy();env['PYTHONPATH']=str(root/'backend')
 process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(agent_port)],cwd=root/'backend',env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 request={'request_id':str(uuid4()),'decision':'approved','expected_sequence':context['sequence'],'expected_sha256':context['sha256']}
 try:
  for _ in range(100):
   if process.poll() is not None:raise RuntimeError('Agent stopped')
   try:
    with urlopen(Request(f'http://127.0.0.1:{agent_port}/api/v1/track-reviews/policy',headers=auth(REVIEW)),timeout=1):pass
    break
   except URLError:time.sleep(.05)
  else:raise RuntimeError('Agent unavailable')
  from mcp import Client
  from mcp.client.stdio import StdioServerParameters
  params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=root/'backend',env={'PYTHONPATH':str(root/'backend'),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_TRACKS_REVIEW_TOKEN':REVIEW,'NEWSRS_AGENT_TRACKS_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'TRACKS_REVIEW,TRACKS_WRITE'})
  async def submit():
   async with Client(params) as mcp:
    result=await mcp.call_tool('request_track_review',{'artifact_id':track,'request':request})
    if result.is_error or result.structured_content['status']!='pending':raise RuntimeError('MCP request setup failed')
  asyncio.run(submit())
 finally:process.terminate();process.communicate(timeout=10)
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
 origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'origin':origin,'track_id':track,'request_id':request['request_id']}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:ui.close();agent.close();engine.dispose();patch.undo()
