"""Disposable UI fixture with no-op edits applied through an actual MCP client."""
import asyncio,json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
base=Path(sys.argv[2]).resolve(strict=True)
if not base.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not base.name.startswith('newsrs-library-noop-') or any(base.iterdir()):raise SystemExit('Expected empty temporary directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_agent_library_edit import setup,READ_STYLE
from test_agent_audio_api import auth
from newsrs.main import app
from newsrs.local_ui import mount_web
from mcp import Client
from mcp.client.stdio import StdioServerParameters
import uvicorn
patch=MonkeyPatch();data,ui,agent,style,item=setup(base,patch);backend=root/'backend'
patch.setenv('NEWSRS_AGENT_PROMPTS_TOKEN','p'*43);patch.setenv('NEWSRS_AGENT_PROMPTS_WRITE_TOKEN','q'*43)
prompt=ui.get('/api/v1/prompts').json()[0]
with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(data))
process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
try:
 for _ in range(100):
  if process.poll() is not None:raise RuntimeError('Agent stopped')
  try:
   with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/music/styles',headers=auth(READ_STYLE)),timeout=1):pass
   break
  except URLError:time.sleep(.05)
 else:raise RuntimeError('Agent unavailable')
 mcp_env={key:value for key,value in env.items() if key.startswith('NEWSRS_AGENT_')}
 mcp_env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_AUDIO_PORT=str(port),NEWSRS_MCP_ALLOWED_SCOPES='MUSIC_STYLES,MUSIC_STYLES_WRITE,CREATION_SETS,CREATION_SETS_WRITE,PROMPTS,PROMPTS_WRITE')
 params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env=mcp_env)
 async def exercise():
  async with Client(params) as mcp:
   for kind,source in [('style',style),('set',item)]:
    identity=source['style_id' if kind=='style' else 'set_id'];values={k:v for k,v in source.items() if k not in ('id','style_id','set_id','sequence','created_at')}
    request={**values,'request_id':str(uuid4()),'expected_revision_id':source['id']};tool='edit_music_style_recoverable' if kind=='style' else 'edit_creation_set_recoverable'
    result=await mcp.call_tool(tool,{('style_id' if kind=='style' else 'set_id'):identity,'data':request})
    if result.is_error or result.structured_content['changed'] or result.structured_content['result_revision_id']!=source['id']:raise RuntimeError('No-op was not preserved')
   result=await mcp.call_tool('edit_prompt_recoverable',{'prompt_id':prompt['id'],'data':{'request_id':str(uuid4()),'expected_revision_id':prompt['current']['id'],'instruction':prompt['current']['instruction']}})
   if result.is_error or result.structured_content['changed'] or result.structured_content['result_revision_id']!=prompt['current']['id']:raise RuntimeError('Prompt no-op was not preserved')
 asyncio.run(exercise())
finally:process.terminate();process.communicate(timeout=10);agent.close()
try:
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128)
 origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'url':origin,'style_id':style['style_id'],'style_revision':style['id'],'set_id':item['set_id'],'set_revision':item['id']}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:ui.close();patch.undo()
