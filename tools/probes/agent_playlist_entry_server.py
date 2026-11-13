"""Disposable playlist review fixture; submit the proposal through real MCP."""
import asyncio,hashlib,json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from uuid import uuid4
from urllib.error import URLError
from urllib.request import Request,urlopen
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=4 or sys.argv[1]!='--disposable-test-data' or sys.argv[3] not in ('add','remove','reorder','noop','reject'):raise SystemExit('Expected disposable data and action')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-playlist-review-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_agent_playlist_changes import setup,READ,WRITE
from test_agent_audio_api import auth
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,ui,agent,tracks=setup(data,patch)
try:
 action={'noop':'reorder','reject':'add'}.get(sys.argv[3],sys.argv[3])
 if action in ('remove','reorder'):
  for revision,track in enumerate(tracks):assert ui.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':revision}).status_code==201
 playlist=ui.get('/api/v1/playlist').json()
 assert ui.put('/api/v1/agent-playlist-entries/settings',json={'mode':'review','expected_revision':0}).status_code==200
 request={'request_id':str(uuid4()),'expected_revision':playlist['revision'],'action':action}
 if action=='add':request.update(artifact_id=tracks[0],expected_sha256=hashlib.sha256((data/'music-artifacts'/f'{tracks[0]}.wav').read_bytes()).hexdigest())
 if action=='remove':request['entry_id']=playlist['entries'][0]['id']
 if action=='reorder':request['entry_ids']=[entry['id'] for entry in (playlist['entries'] if sys.argv[3]=='noop' else reversed(playlist['entries']))]
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
 env=os.environ.copy();env['PYTHONPATH']=str(root/'backend')
 process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(agent_port)],cwd=root/'backend',env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 try:
  for _ in range(100):
   if process.poll() is not None:raise RuntimeError('Agent stopped')
   try:
    with urlopen(Request(f'http://127.0.0.1:{agent_port}/api/v1/playlist',headers=auth(READ)),timeout=1):pass
    break
   except URLError:time.sleep(.05)
  else:raise RuntimeError('Agent unavailable')
  from mcp import Client
  from mcp.client.stdio import StdioServerParameters
  params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=root/'backend',env={'PYTHONPATH':str(root/'backend'),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_PLAYLIST_TOKEN':READ,'NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'PLAYLIST,PLAYLIST_WRITE'})
  async def submit():
   async with Client(params) as mcp:
    result=await mcp.call_tool('playlist_request_entry_change',{'request':request})
    if result.is_error or result.structured_content['status']!='pending':raise RuntimeError('MCP request setup failed')
  asyncio.run(submit())
 finally:process.terminate();process.communicate(timeout=10)
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
 origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'origin':origin,'request_id':request['request_id'],'action':action,'revision':playlist['revision']}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:ui.close();agent.close();engine.dispose();patch.undo()
