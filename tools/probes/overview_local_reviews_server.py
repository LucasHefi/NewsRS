"""Disposable local review fixture with an actual stdio MCP proposal."""
import asyncio,json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=3 or sys.argv[1]!='--disposable-test-data':raise SystemExit('Expected disposable data')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-ace-review-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_job_queue import fixture_queue
from test_agent_acestep_mcp import READ,WRITE
from test_agent_audio_api import auth
from newsrs import acestep_settings
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();_,engine,_,_,local,*_=fixture_queue(data,patch)
patch.setenv('NEWSRS_AGENT_ACESTEP_SETTINGS_READ_TOKEN',READ);patch.setenv('NEWSRS_AGENT_ACESTEP_SETTINGS_WRITE_TOKEN',WRITE);patch.delenv('NEWSRS_ACESTEP_ROOT',raising=False)
_,token=acestep_settings.save(str(data/'previous-runtime'),None)
proposal={'request_id':str(uuid4()),'root':None,'expected_token':token,'expected_policy_revision':0}
try:
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
 env=os.environ.copy();env['PYTHONPATH']=str(root/'backend')
 process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=root/'backend',env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 try:
  for _ in range(100):
   if process.poll() is not None:raise RuntimeError('Agent stopped')
   try:
    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/models/acestep/policy',headers=auth(READ)),timeout=1):pass
    break
   except URLError:time.sleep(.05)
  else:raise RuntimeError('Agent unavailable')
  from mcp import Client
  from mcp.client.stdio import StdioServerParameters
  params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=root/'backend',env={'PYTHONPATH':str(root/'backend'),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_ACESTEP_SETTINGS_READ_TOKEN':READ,'NEWSRS_AGENT_ACESTEP_SETTINGS_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'ACESTEP_SETTINGS_READ,ACESTEP_SETTINGS_WRITE'})
  async def submit():
   async with Client(params) as mcp:
    result=await mcp.call_tool('request_acestep_settings',{'request':proposal})
    if result.is_error or result.structured_content['status']!='pending':raise RuntimeError('MCP request setup failed')
  asyncio.run(submit())
 finally:process.terminate();process.communicate(timeout=10)
 from newsrs import agent_dataset_journal as dataset,agent_plugin_journal as plugins
 from test_plugin_registry import copy_plugin
 patch.setenv('NEWSRS_BASE_DATA_DIR',str(data));patch.setenv('NEWSRS_DATASET_SWITCH_LAUNCHER','1')
 ds={'request_id':str(uuid4()),'target':'original','expected_active':'','expected_next':'','expected_revision':None,'expected_policy_revision':0}
 dataset.propose(ds)
 approved={**ds,'request_id':str(uuid4())};dataset.propose(approved);dataset.approve(approved['request_id'])
 manifest=copy_plugin(data);info=plugins.inspect(str(manifest));plugin={'request_id':str(uuid4()),'action':'add','plugin_id':info['plugin_id'],'path':str(manifest),'version':info['version'],'manifest_sha256':info['manifest_sha256'],'enabled':None,'expected_revision':None,'expected_policy_revision':0}
 plugins.propose(plugin)
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128);origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'origin':origin,'request_id':proposal['request_id'],'dataset_id':ds['request_id'],'plugin_id':plugin['request_id']}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:local.close();engine.dispose();patch.undo()
