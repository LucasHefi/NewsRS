"""Opt-in end-to-end MCP test with a synthetic stream and synthetic VST3."""
import asyncio,http.client,json,os,socket,subprocess,sys,threading,time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs.vst3_snapshot import stage_vst3
from test_job_queue import fixture_queue
from test_sandbox_live_audio import constant_track


def test_mcp_live_skip_and_effect(tmp_path,monkeypatch):
    host=os.environ.get('NEWSRS_TEST_VST3_HOST');plugin=os.environ.get('NEWSRS_TEST_VST3_PLUGIN')
    if not host or not plugin:pytest.skip('synthetic VST3 fixture not configured')
    _,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    (tmp_path/'music-artifacts').mkdir(mode=0o700)
    tracks=[constant_track(tmp_path,queue,spec.lyric_revision_id,'mcp-hls-'+str(i),i,seconds=30) for i in (2,3)]
    for i,track in enumerate(tracks):
        assert ui.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
        assert ui.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':i}).status_code==201
    assert ui.put('/api/v1/playlist/rules',json={'repeat':True,'skip_invalid':False,'expected_revision':0}).status_code==200
    entries=[item['id'] for item in ui.get('/api/v1/playlist').json()['entries']]
    encoder=tmp_path/'passthrough';encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n');encoder.chmod(0o700)
    with stage_vst3(host,plugin) as snapshot:signature=snapshot['signature']
    effect={'host_path':str(Path(host).resolve()),'plugin_path':str(Path(plugin).resolve()),'class_id':'4E5253544553544C4154454E43593031','snapshot_signature':signature,'parameters':[],'confirmed':True}
    def port():
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
    ui_port,api_port=port(),port()
    while api_port==ui_port:api_port=port()
    backend=Path(__file__).resolve().parents[1]
    tokens={'NEWSRS_AGENT_HLS_STATUS_TOKEN':'r'*43,'NEWSRS_AGENT_HLS_SKIP_TOKEN':'k'*43,'NEWSRS_AGENT_HLS_EFFECT_TOKEN':'e'*43}
    env=os.environ.copy();env.update(tokens,PYTHONPATH=str(backend),NEWSRS_AGENT_LOCAL_UI_PORT=str(ui_port))
    boot="import newsrs.obs_hls_runtime as h; h.verify_ffmpeg=lambda path: True; import uvicorn; uvicorn.run('newsrs.main:app',host='127.0.0.1',port="+str(ui_port)+",proxy_headers=False)"
    commands=[[sys.executable,'-c',boot],[sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(api_port),'--no-proxy-headers']]
    processes=[subprocess.Popen(cmd,cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for cmd in commands]
    conn=None;reader=None
    def ordinary(path,method='GET',value=None):
        body=json.dumps(value).encode() if value is not None else (b'' if method=='POST' else None)
        with urlopen(Request(f'http://127.0.0.1:{ui_port}{path}',data=body,method=method,headers={'Content-Type':'application/json'}),timeout=40) as response:return json.load(response)
    try:
        for p,path,headers in [(ui_port,'/api/v1/health',{}),(api_port,'/api/v1/hls-bridge/status',{'Authorization':'Bearer '+tokens['NEWSRS_AGENT_HLS_STATUS_TOKEN']})]:
            for _ in range(150):
                if any(proc.poll() is not None for proc in processes):raise AssertionError('Test service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{p}{path}',headers=headers),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Test service unavailable')
        started=ordinary('/api/v1/obs/hls-bridge/start','POST',{'allow_local_clients':True,'ffmpeg_path':str(encoder),'live_vst3':effect})
        conn=http.client.HTTPConnection('127.0.0.1',started['port'],timeout=20);conn.request('GET','/live/audio.ts');response=conn.getresponse()
        assert response.status==200 and len(response.read(4096))==4096
        def drain():
            try:
                while response.read(4096):pass
            except (OSError,http.client.HTTPException):pass
        reader=threading.Thread(target=drain,daemon=True);reader.start()
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={**tokens,'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(api_port),'NEWSRS_MCP_ALLOWED_SCOPES':'HLS_STATUS,HLS_SKIP,HLS_EFFECT'})
        async def call(mcp,name,data):
            result=await mcp.call_tool(name,data);assert not result.is_error,(name,result)
            return result.structured_content
        async def until(mcp,name,predicate):
            end=time.monotonic()+15
            while time.monotonic()<end:
                sample=await call(mcp,name,{})
                if predicate(sample['observation']):return sample
                await asyncio.sleep(.05)
            pytest.fail('Did not reach expected state: '+name)
        async def scenario():
            async with Client(params) as mcp:
                sample=await until(mcp,'get_hls_bridge_control',lambda x:x['state']=='playing' and x['entry_id']==entries[0])
                original=sample['observation']['playback_id'];epoch=sample['bridge']['epoch']
                skip={'request_id':str(uuid4()),'action':'skip','epoch':epoch,'playback_id':original}
                assert (await call(mcp,'request_hls_skip',{'request':skip}))['status']=='pending'
                assert ordinary('/api/v1/agent-hls-control/requests/'+skip['request_id']+'/accept','POST')['status']=='approved'
                receipt=await call(mcp,'execute_hls_skip',{'request_id':skip['request_id']});assert receipt['result']=='applied'
                assert await call(mcp,'execute_hls_skip',{'request_id':skip['request_id']})==receipt
                following=await until(mcp,'get_hls_bridge_control',lambda x:x['state']=='playing' and x['entry_id']==entries[1])
                assert following['observation']['playback_id']!=original
                stale={**skip,'request_id':str(uuid4())}
                assert (await mcp.call_tool('request_hls_skip',{'request':stale})).is_error
                current=await until(mcp,'get_hls_bridge_effect_control',lambda x:x['state']=='active' and not x['pending'])
                effect_status=await until(mcp,'get_hls_bridge_effect_status',lambda x:x['state']=='active')
                assert effect_status['bridge']['epoch']==current['bridge']['epoch']
                assert isinstance(effect_status['observation']['clipped_samples'],int)
                assert effect_status['observation']['latency_frames'] is None or effect_status['observation']['latency_frames']>=0
                old=current['observation']['session_id']
                request={'request_id':str(uuid4()),'action':'effect-bypass','epoch':current['bridge']['epoch'],'session_id':old,'bypassed':True}
                assert (await call(mcp,'request_hls_effect',{'request':request}))['status']=='pending'
                assert ordinary('/api/v1/agent-hls-control/requests/'+request['request_id']+'/accept','POST')['status']=='approved'
                result=await call(mcp,'execute_hls_effect',{'request_id':request['request_id']});assert result['result']=='applied'
                settled=await until(mcp,'get_hls_bridge_effect_control',lambda x:x['state']=='active' and x['bypassed'] and not x['pending'])
                assert settled['observation']['session_id']==old
                assert await call(mcp,'get_hls_control_request',{'request_id':request['request_id']})==result
                reset={**request,'request_id':str(uuid4()),'bypassed':False}
                assert (await call(mcp,'request_hls_effect',{'request':reset}))['status']=='pending'
                assert ordinary('/api/v1/agent-hls-control/requests/'+reset['request_id']+'/accept','POST')['status']=='approved'
                assert (await call(mcp,'execute_hls_effect',{'request_id':reset['request_id']}))['result']=='applied'
                await until(mcp,'get_hls_bridge_effect_control',lambda x:x['state']=='active' and not x['bypassed'] and not x['pending'])
        asyncio.run(scenario())
    finally:
        try:ordinary('/api/v1/obs/hls-bridge/stop','POST')
        except Exception:pass
        if conn:conn.close()
        if reader:reader.join(timeout=5)
        for proc in processes:proc.terminate()
        for proc in processes:proc.wait(timeout=10)
        engine.dispose()
