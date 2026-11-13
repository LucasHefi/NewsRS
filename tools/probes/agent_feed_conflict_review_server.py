"""Disposable conflict fixture with a real stdio MCP request."""
import asyncio,json,os,socket,subprocess,sys,tempfile,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
root=Path(__file__).resolve().parents[2]
if len(sys.argv)!=4 or sys.argv[1]!='--disposable-test-data' or sys.argv[3] not in ('skip','assign','create','reopen'):raise SystemExit('Expected disposable data and action')
data=Path(sys.argv[2]).resolve(strict=True)
if not data.is_relative_to(Path(tempfile.gettempdir()).resolve()) or not data.name.startswith('newsrs-feed-conflict-review-') or any(data.iterdir()):raise SystemExit('Expected empty disposable directory')
sys.path[:0]=[str(root/'backend'),str(root/'backend/tests')]
from pytest import MonkeyPatch
from test_feed_conflicts import setup
from test_agent_feed_conflict import prepare,request,READ,WRITE
from test_agent_audio_api import auth
from newsrs.main import app
from newsrs.local_ui import mount_web
import uvicorn
patch=MonkeyPatch();fixture=setup.__wrapped__(data,patch)
if sys.argv[3]=='create':
 fixture[2]['body']=b'<rss><channel><item><guid>new</guid><title>Varianta A</title></item><item><guid>new</guid><title>Varianta B</title></item></channel></rss>'
 from test_agent_audio_api import client as agent_client
 patch.setenv('NEWSRS_AGENT_NEWS_TOKEN',READ);patch.setenv('NEWSRS_AGENT_FEED_CONFLICT_WRITE_TOKEN',WRITE)
 ui,feed,_,_,_=fixture;agent=agent_client();path='/api/v1/feeds/'+feed['id']
 if ui.post(path+'/refresh').json()['conflicts']!=2:raise RuntimeError('Synthetic conflicts missing')
 conflict=ui.get(path+'/conflicts').json()['items'][0];url=path+'/conflicts/'+conflict['id'];ctx=agent.get(url+'/action-context',headers=auth(READ)).json()
else:ui,agent,_,feed,conflict,url,ctx=prepare(fixture,patch)
try:
 action=sys.argv[3];kwargs={}
 if action=='reopen':
  first=request(ctx,'skip');result=agent.post(url+'/requests',headers=auth(WRITE),json=first)
  if result.status_code!=200 or ui.post('/api/v1/agent-feed-conflicts/requests/'+first['request_id']+'/accept').status_code!=200:raise RuntimeError('Synthetic skip failed')
  ctx=agent.get(url+'/action-context',headers=auth(READ)).json()

 if action=='assign':
  candidate=conflict['snapshot']['candidates'][0];kwargs={'article_id':candidate['id'],'expected_revision_id':candidate['revision_id']}
 proposal=request(ctx,action,**kwargs)
 with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
 env=os.environ.copy();env['PYTHONPATH']=str(root/'backend')
 process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=root/'backend',env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 try:
  for _ in range(100):
   if process.poll() is not None:raise RuntimeError('Agent stopped')
   try:
    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/feeds',headers=auth(READ)),timeout=1):pass
    break
   except URLError:time.sleep(.05)
  else:raise RuntimeError('Agent unavailable')
  from mcp import Client
  from mcp.client.stdio import StdioServerParameters
  params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=root/'backend',env={'PYTHONPATH':str(root/'backend'),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_NEWS_TOKEN':READ,'NEWSRS_AGENT_FEED_CONFLICT_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS,FEED_CONFLICT_WRITE'})
  async def submit():
   async with Client(params) as mcp:
    result=await mcp.call_tool('request_feed_conflict_action',{'feed_id':feed['id'],'conflict_id':conflict['id'],'request':proposal})
    if result.is_error or result.structured_content['status']!='pending':raise RuntimeError('MCP request setup failed')
  asyncio.run(submit())
 finally:process.terminate();process.communicate(timeout=10)
 listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(128);origin=f'http://127.0.0.1:{listener.getsockname()[1]}';app.state.desktop_origin=origin;mount_web(app,root/'frontend/dist')
 print(json.dumps({'origin':origin,'feed_id':feed['id'],'conflict_id':conflict['id'],'request_id':proposal['request_id'],'action':action}),flush=True)
 uvicorn.Server(uvicorn.Config(app,log_level='warning',proxy_headers=False,access_log=False)).run(sockets=[listener])
finally:ui.close();agent.close();patch.undo()
