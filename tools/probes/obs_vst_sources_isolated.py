"""Read and identity-check VST2 sources in a disposable real OBS instance."""
import sys
import obs_runtime_isolation as isolation

isolation.NEWSRS_EXPERIMENT = r'''
import asyncio,json,os,socket,sys,threading,wave
from pathlib import Path
from uuid import uuid4
sys.path[:0]=['/work/backend','/work/packages']
from fastapi.testclient import TestClient
from websockets.asyncio.client import connect
from newsrs.obs_status import _receive,_send,_token
from newsrs.main import app
from newsrs import obs_vst
config=json.loads(sys.stdin.readline())
async def main():
 with wave.open('/work/home/synthetic.wav','wb') as output:
  output.setnchannels(2);output.setsampwidth(2);output.setframerate(48000);output.writeframes(bytes(48000*4))
 async with connect('ws://127.0.0.1:'+str(config['port']),proxy=None) as ws:
  hello=await _receive(ws);auth=hello['d']['authentication']
  await _send(ws,{'op':1,'d':{'rpcVersion':1,'authentication':_token(config['password'],auth['salt'],auth['challenge']),'eventSubscriptions':0}})
  assert (await _receive(ws))['op']==2
  async def call(kind,payload=None):
   req={'requestType':kind,'requestId':str(uuid4())}
   if payload is not None:req['requestData']=payload
   await _send(ws,{'op':6,'d':req});reply=await _receive(ws)
   assert reply['op']==7 and reply['d']['requestId']==req['requestId'] and reply['d']['requestStatus']['result'] is True
   return reply['d'].get('responseData',{})
  scene=(await call('GetCurrentProgramScene'))['currentProgramSceneName']
  created=await call('CreateInput',{'sceneName':scene,'inputName':'NewsRS synthetic audio','inputKind':'ffmpeg_source',
    'inputSettings':{'is_local_file':True,'local_file':'/work/home/synthetic.wav','looping':True},'sceneItemEnabled':False})
  await call('CreateInput',{'sceneName':scene,'inputName':'NewsRS synthetic image','inputKind':'color_source_v3',
    'inputSettings':{'color':4294901760},'sceneItemEnabled':False})
  await call('CreateSourceFilter',{'sourceName':'NewsRS synthetic audio','filterName':'NewsRS synthetic compressor',
    'filterKind':'vst_filter','filterSettings':{'plugin_path':'/work/vst/compressor-stereo.so'}})
  ident=created['inputUuid']; calls=[]; original=obs_vst._call
  async def audit(socket,name,payload=None):
   calls.append(name);return await original(socket,name,payload)
  obs_vst._call=audit
  c=TestClient(app,client=('127.0.0.1',1234));credentials={'port':config['port'],'password':config['password']}
  response=c.post('/api/v1/obs/vst/sources',json=credentials)
  assert response.status_code==200 and response.headers['cache-control']=='no-store'
  sources=response.json()['sources'];audio=next(x for x in sources if x['source_name']=='NewsRS synthetic audio')
  assert audio['source_uuid']==ident and any(x['source_name']=='NewsRS synthetic image' for x in sources)
  listing_calls=list(calls);calls.clear()
  result=c.post('/api/v1/obs/vst/inspect',json={**credentials,'source_name':audio['source_name'],'expected_source_uuid':ident})
  assert result.status_code==200 and result.json()['source_uuid']==ident
  assert result.json()['filters'][0]['plugin']=='compressor-stereo.so'
  bad=c.post('/api/v1/obs/vst/inspect',json={**credentials,'source_name':audio['source_name'],'expected_source_uuid':str(uuid4())})
  assert bad.status_code==409
  mapped=all('/work/vst/'+n in Path('/proc/'+str(config['obs_pid'])+'/maps').read_text(errors='replace') for n in ('compressor-stereo.so','liblsp-plugins-vst2.so'))
  assert mapped and listing_calls==['GetInputList'] and not any(n.startswith(('Set','Create','Remove')) for n in calls)
  # Use an isolated database and an actual stdio MCP client; OBS credentials
  # stay in the agent service and are not given to the MCP subprocess.
  from newsrs.migrate import upgrade_database
  from newsrs.agent_audio_api import app as agent_app
  from mcp import Client
  from mcp.client.stdio import StdioServerParameters
  import uvicorn
  data=Path('/work/home/agent-data');data.mkdir()
  os.environ.update(NEWSRS_DATA_DIR=str(data),NEWSRS_AGENT_OBS_VST_PORT=str(config['port']),
                    NEWSRS_AGENT_OBS_VST_PASSWORD=config['password'],NEWSRS_AGENT_OBS_VST_READ_TOKEN='r'*43,
                    NEWSRS_AGENT_OBS_VST_WRITE_TOKEN='w'*43)
  upgrade_database(data/'newsrs.sqlite3')
  agent_client=TestClient(agent_app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
  agent_probe=agent_client.post('/api/v1/obs/vst/inspect',headers={'Authorization':'Bearer '+'r'*43},json={'source_name':audio['source_name'],'source_uuid':ident})
  if agent_probe.status_code!=200:raise RuntimeError('Agent inspect failed: '+str(agent_probe.status_code)+' '+agent_probe.text[:500])
  agent_client.close()
  with socket.socket() as probe:probe.bind(('127.0.0.1',0));agent_port=probe.getsockname()[1]
  server=uvicorn.Server(uvicorn.Config(agent_app,host='127.0.0.1',port=agent_port,log_level='warning',proxy_headers=False,access_log=False))
  thread=threading.Thread(target=server.run,daemon=True);thread.start()
  try:
   for _ in range(200):
    if server.started:break
    await asyncio.sleep(.05)
   else:raise RuntimeError('Agent API did not start')
   import httpx
   async with httpx.AsyncClient(base_url='http://127.0.0.1:'+str(agent_port),trust_env=False) as client:
    check=await client.post('/api/v1/obs/vst/inspect',headers={'Authorization':'Bearer '+'r'*43},json={'source_name':audio['source_name'],'source_uuid':ident})
    if check.status_code!=200:raise RuntimeError('Network agent inspect failed: '+str(check.status_code)+' '+check.text[:500])
   code="import sys;sys.path[:0]=['/work/backend','/work/packages'];from newsrs.mcp_audio_server import mcp;mcp.run(transport='stdio')"
   params=StdioServerParameters(command=sys.executable,args=['-I','-S','-c',code],env={
      'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_OBS_VST_READ_TOKEN':'r'*43,
      'NEWSRS_AGENT_OBS_VST_WRITE_TOKEN':'w'*43,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_VST_READ,OBS_VST_WRITE'})
   async with Client(params) as mcp:
    async def inspected():
     value=await mcp.call_tool('inspect_obs_vst_source',{'source_name':audio['source_name'],'source_uuid':ident})
     assert not value.is_error,value
     return value.structured_content
    async def observed():return (await call('GetSourceFilter',{'sourceName':audio['source_name'],'filterName':'NewsRS synthetic compressor'}))['filterEnabled']
    original_enabled=await observed()
    for desired in (not original_enabled,original_enabled):
     state=await inspected();selected=state['filters'][0]
     proposal={'request_id':str(uuid4()),'source_name':audio['source_name'],'source_uuid':ident,
               'filter_name':selected['name'],'expected_settings_sha256':selected['settings_sha256'],
               'expected_index':selected['index'],'expected_enabled':selected['enabled'],
               'expected_stream_active':state['stream_active'],'expected_recording_active':state['recording_active'],'enabled':desired}
     request=await mcp.call_tool('request_obs_vst_toggle',{'request':proposal})
     assert not request.is_error and request.structured_content['status']=='pending',request
     assert (await mcp.call_tool('execute_obs_vst_toggle',{'request_id':proposal['request_id']})).is_error
     assert await observed()==selected['enabled']
     approved=c.post('/api/v1/agent-obs-vst/requests/'+proposal['request_id']+'/accept')
     assert approved.status_code==200 and approved.json()['status']=='approved'
     assert await observed()==selected['enabled']
     result=await mcp.call_tool('execute_obs_vst_toggle',{'request_id':proposal['request_id']})
     assert not result.is_error and result.structured_content['status']=='completed' and result.structured_content['result']=='changed',result
     assert await observed()==desired
     replay=await mcp.call_tool('execute_obs_vst_toggle',{'request_id':proposal['request_id']})
     assert not replay.is_error and replay.structured_content==result.structured_content
  finally:
   server.should_exit=True;await asyncio.to_thread(thread.join,10)
   if thread.is_alive():raise RuntimeError('Agent API did not stop')
  print(json.dumps({'ok':True,'real_obs':True,'real_vst2_loaded':mapped,'audio_and_visual_sources_found':True,
   'selected_identity_verified':True,'incorrect_identity_rejected':True,'list_requests':listing_calls,'inspect_read_only':True,
   'real_mcp':True,'agent_approval_and_toggle_both_directions':True,'actual_filter_readback':True,'receipt_replay':True}))
asyncio.run(main())
'''
sys.argv=[sys.argv[0],'--obs-vst-managed']
raise SystemExit(isolation.main())
