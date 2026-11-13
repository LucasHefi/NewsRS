"""Isolated scene-review fixture; it does not connect to OBS."""
import asyncio,json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from uuid import uuid4
from urllib.error import URLError
from urllib.request import Request,urlopen
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-scene-review-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_agent_scene_library import setup,proposal,READ,WRITE
from test_agent_audio_api import auth
from test_visual_media import upload
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();engine,ui,agent=setup(data,patch)
try:
 scene=ui.post('/api/v1/visual/scenes',json={'name':'Původní scéna','text_layers':[{'content':'Původní titulek'}]}).json()
 asset=upload(ui,title='Testovaci%20obrazek').json()
 request=proposal(scene['revision']);request['name']='Navržená scéna'
 request['items']=[{'asset_id':asset['id'],'duration_seconds':10,'fit':'contain','caption':'Ukázka'}]
 request['overlays']=[{'asset_id':asset['id'],'x_percent':75,'y_percent':5,'width_percent':20,'opacity_percent':100}]
 request['text_layers']=[{'content':'Testovací titulek','x_percent':5,'y_percent':10,'width_percent':60,'size_percent':4,'opacity_percent':100,'color':'#FFFFFF','background':'dark','alignment':'left'}]
 invalid=proposal(scene['revision']);invalid['name']='Návrh bez média';invalid['items']=[{'asset_id':str(uuid4()),'duration_seconds':10,'fit':'contain','caption':''}]
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));agent_port=sock.getsockname()[1]
 env=os.environ.copy();env['PYTHONPATH']=str(root/'backend')
 process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(agent_port)],cwd=root/'backend',env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 try:
  for _ in range(100):
   if process.poll() is not None:raise RuntimeError('Agent stopped')
   try:
    with urlopen(Request(f'http://127.0.0.1:{agent_port}/api/v1/scene-library-policy',headers=auth(READ)),timeout=1):pass
    break
   except URLError:time.sleep(.05)
  else:raise RuntimeError('Agent unavailable')
  from mcp import Client
  from mcp.client.stdio import StdioServerParameters
  params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=root/'backend',env={'PYTHONPATH':str(root/'backend'),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_SCENES_TOKEN':READ,'NEWSRS_AGENT_SCENES_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'SCENES,SCENES_WRITE'})
  async def submit():
   async with Client(params) as mcp:
    for item in (request,invalid):
     result=await mcp.call_tool('request_scene_library_change',{'scene_id':scene['id'],'proposal':item})
     if result.is_error or result.structured_content['status']!='pending':raise RuntimeError('MCP request setup failed')
  asyncio.run(submit())
 finally:
  process.terminate();process.communicate(timeout=10)
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
 origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'origin':origin,'scene_id':scene['id'],'asset_id':asset['id'],'request_id':request['request_id'],'invalid_id':invalid['request_id'],'real_mcp':True}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:ui.close();agent.close();engine.dispose();patch.undo()
