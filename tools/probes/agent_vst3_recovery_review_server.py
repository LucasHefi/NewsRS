"""Disposable VST3 recovery review fixture with a real stdio MCP proposal."""
import asyncio,json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-vst3-recovery-review-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_vst3_preview import prepared
from test_agent_vst3_recovery import case,interrupted,proposal,READ,RECOVER,DISCARD
from test_agent_audio_api import auth
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();generator=prepared.__wrapped__(data,patch);fixture=next(generator);local,ui,agent,track,render_data=case.__wrapped__(fixture,patch)
target=interrupted((local,ui,agent,track,render_data),patch);request=proposal(agent,target)
try:
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
 env=os.environ.copy();env['PYTHONPATH']=str(root/'backend')
 process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=root/'backend',env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 try:
  for _ in range(100):
   if process.poll() is not None:raise RuntimeError('Agent stopped')
   try:
    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/vst3-recovery/policy/recover',headers=auth(READ)),timeout=1):pass
    break
   except URLError:time.sleep(.05)
  else:raise RuntimeError('Agent unavailable')
  from mcp import Client
  from mcp.client.stdio import StdioServerParameters
  params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=root/'backend',env={'PYTHONPATH':str(root/'backend'),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VST3_RECOVERY_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_RECOVER_TOKEN':RECOVER,'NEWSRS_AGENT_VST3_DISCARD_TOKEN':DISCARD,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_RECOVERY_READ,VST3_RECOVER,VST3_DISCARD'})
  async def submit():
   async with Client(params) as mcp:
    result=await mcp.call_tool('request_vst3_recover',{'data':request})
    if result.is_error or result.structured_content['status']!='pending':raise RuntimeError('MCP request setup failed')
  asyncio.run(submit())
 finally:process.terminate();process.communicate(timeout=10)
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128);origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'origin':origin,'request_id':request['request_id'],'artifact_id':target}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:local.close();ui.close();agent.close();generator.close();patch.undo()
