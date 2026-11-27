from concurrent.futures import ThreadPoolExecutor
import sqlite3
import time
from uuid import uuid4
import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session
from newsrs import agent_hls_control as hls
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from test_job_queue import fixture_queue

def setup(tmp_path,monkeypatch):
    db,engine,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setattr(hls,'_check',lambda _: 'a'*64)
    return db,engine

def proposal(action='stop'):
    return hls.Proposal(request_id=str(uuid4()),action=action,epoch='b'*32)

def run(engine,fn,*args):
    with Session(engine) as session:return fn(*args,session)

def test_review_idempotency_and_single_claim(tmp_path,monkeypatch):
    _,engine=setup(tmp_path,monkeypatch);data=proposal()
    try:
        first=run(engine,hls.submit,data);assert first.status=='pending'
        assert run(engine,hls.submit,data)==first
        with pytest.raises(HTTPException):run(engine,hls.submit,data.model_copy(update={'epoch':'c'*32}))
        assert run(engine,hls.accept,data.request_id).status=='approved'
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(lambda _:run(engine,hls.claim,data.request_id),range(2)))
        assert sum(claimed for _,claimed in outcomes)==1
        assert run(engine,hls.take,data.request_id)[1]=='a'*64
        assert run(engine,hls.finish,data.request_id,'applied').status=='completed'
        assert run(engine,hls.submit,data).result=='applied'
        assert run(engine,hls.claim,data.request_id)[1] is False
    finally:engine.dispose()

def test_local_lookup_reports_review_and_does_not_cache(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from newsrs.main import app
    _,engine=setup(tmp_path,monkeypatch);data=proposal()
    try:
        run(engine,hls.submit,data)
        with TestClient(app) as ui:
            url='/api/v1/agent-hls-control/requests/'+data.request_id
            response=ui.get(url);assert response.status_code==200 and response.json()['status']=='pending'
            assert response.headers['cache-control']=='private, no-store'
            approved=ui.post(url+'/accept');assert approved.status_code==200 and approved.json()['status']=='approved'
            assert ui.get(url).json()==approved.json()
            assert ui.get('/api/v1/agent-hls-control/requests/'+str(uuid4())).status_code==404
    finally:engine.dispose()

def test_policy_expiry_and_uncertain_outcome(tmp_path,monkeypatch):
    _,engine=setup(tmp_path,monkeypatch);data=proposal()
    try:
        assert run(engine,hls.submit,data).status=='pending'
        assert run(engine,hls.set_policy,'stop','direct',0)=={'revision':1,'mode':'direct'}
        assert run(engine,hls.lookup,data.request_id).status=='expired'
        fresh=proposal();assert run(engine,hls.submit,fresh).status=='approved'
        assert run(engine,hls.claim,fresh.request_id)[1]
        future=time.time()+91;monkeypatch.setattr(hls.time,'time',lambda:future)
        assert run(engine,hls.lookup,fresh.request_id).status=='uncertain'
        assert run(engine,hls.claim,fresh.request_id)[1] is False
        assert run(engine,hls.finish,fresh.request_id,'applied').status=='uncertain'
    finally:engine.dispose()

def test_backup_restore_interrupts_running_and_rejects_corruption(tmp_path,monkeypatch):
    db,engine=setup(tmp_path,monkeypatch);data=proposal()
    try:
        run(engine,hls.set_policy,'stop','direct',0);run(engine,hls.submit,data);run(engine,hls.claim,data.request_id)
        archive=tmp_path/'hls.zip';create_backup(tmp_path,archive);dest=tmp_path/'restored';restore_backup(archive,dest)
        with sqlite3.connect(dest/'newsrs.sqlite3') as c:
            assert c.execute('SELECT status FROM agent_hls_control_requests').fetchone()==('uncertain',)
            assert c.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
        with sqlite3.connect(db) as c:c.execute("UPDATE agent_hls_control_requests SET dataset_tag='broken'")
        with pytest.raises(BackupError):create_backup(tmp_path,tmp_path/'bad.zip')
    finally:engine.dispose()

def test_restore_schema_76_adds_request_tables(tmp_path,monkeypatch):
    db,engine=setup(tmp_path,monkeypatch)
    try:
        engine.dispose()
        with sqlite3.connect(db) as c:
            c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy')
            c.execute('ALTER TABLE local_player_report DROP COLUMN buffering');c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0076_agent_local_start'")
        archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0076_agent_local_start');dest=tmp_path/'restored';restore_backup(archive,dest)
        with sqlite3.connect(dest/'newsrs.sqlite3') as c:
            assert c.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
            assert c.execute('SELECT count(*) FROM agent_hls_control_requests').fetchone()==(0,)
    finally:engine.dispose()

def test_checks_actual_session_and_pending_flags(monkeypatch):
    from newsrs import agent_hls_status as state
    context=state.Context(status='running',port=12345,epoch='b'*32,effect_enabled=True,observed_at=time.time())
    monkeypatch.setattr(state,'context',lambda:context)
    monkeypatch.setattr(state,'_dataset_tag',lambda:'a'*64)
    current=state.Control(state='playing',entry_id=str(uuid4()),playback_id='c'*32,skip_pending=False)
    monkeypatch.setattr(state,'control',lambda:state.ControlSample(bridge=context,observation=current))
    data=hls.Proposal(request_id=str(uuid4()),action='skip',epoch='b'*32,playback_id='c'*32)
    assert hls._check(data)=='a'*64
    monkeypatch.setattr(state,'control',lambda:state.ControlSample(bridge=context,observation=current.model_copy(update={'skip_pending':True})))
    with pytest.raises(HTTPException):hls._check(data)
    effect=state.EffectControl(state='active',session_id='d'*32,bypassed=False,pending=False)
    monkeypatch.setattr(state,'effect_control',lambda:state.EffectControlSample(bridge=context,observation=effect))
    effect_data=hls.Proposal(request_id=str(uuid4()),action='effect-bypass',epoch='b'*32,session_id='d'*32,bypassed=True)
    assert hls._check(effect_data)=='a'*64
    monkeypatch.setattr(state,'effect_control',lambda:state.EffectControlSample(bridge=context,observation=effect.model_copy(update={'session_id':'e'*32})))
    with pytest.raises(HTTPException):hls._check(effect_data)
    with pytest.raises(ValueError):hls.Proposal(request_id=str(uuid4()),action='start',epoch='b'*32,start={'allow_local_clients':False})

def test_api_review_scopes_and_dispatch_once(tmp_path,monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from test_agent_audio_api import client,auth
    _,engine=setup(tmp_path,monkeypatch)
    read='r'*43;stop='s'*43;start='t'*43
    monkeypatch.setenv('NEWSRS_AGENT_HLS_STATUS_TOKEN',read);monkeypatch.setenv('NEWSRS_AGENT_HLS_STOP_TOKEN',stop);monkeypatch.setenv('NEWSRS_AGENT_HLS_START_TOKEN',start)
    monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT','18765')
    ui=TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234));agent=client()
    calls=[]
    monkeypatch.setattr(hls.manager,'agent_apply_if_current',lambda **kwargs:calls.append(kwargs) or {'status':'stopped','port':None})
    original=httpx.Client
    def handler(request):
        assert 'authorization' not in request.headers
        response=ui.post(request.url.path)
        return httpx.Response(response.status_code,headers={'content-type':'application/json'},stream=httpx.ByteStream(response.content))
    def factory(**kwargs):kwargs['transport']=httpx.MockTransport(handler);return original(**kwargs)
    monkeypatch.setattr(httpx,'Client',factory)
    data=proposal().model_dump(mode='json');request_id=data['request_id']
    try:
        path='/api/v1/hls-control/requests'
        assert agent.post(path,headers=auth(start),json=data).status_code==403
        assert agent.post(path,headers=auth(stop),json=data).json()['status']=='pending'
        assert agent.post('/api/v1/hls-control/execute',headers=auth(stop),json={'action':'stop','request_id':request_id}).status_code==409
        assert ui.post(f'/api/v1/agent-hls-control/requests/{request_id}/accept').json()['status']=='approved'
        done=agent.post('/api/v1/hls-control/execute',headers=auth(stop),json={'action':'stop','request_id':request_id})
        assert done.status_code==200 and done.json()['result']=='applied' and len(calls)==1
        assert agent.post('/api/v1/hls-control/execute',headers=auth(stop),json={'action':'stop','request_id':request_id}).json()==done.json()
        assert agent.get(path+'/'+request_id,headers=auth(read)).json()==done.json() and len(calls)==1
        assert ui.post(f'/api/v1/agent-hls-control/requests/{request_id}/dispatch').json()==done.json() and len(calls)==1
    finally:engine.dispose()

def test_real_mcp_start_review_and_stop(tmp_path,monkeypatch):
    import asyncio,json,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,*_=fixture_queue(tmp_path,monkeypatch)
    def port():
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
    ui_port,agent_port=port(),port()
    while agent_port==ui_port:agent_port=port()
    encoder=tmp_path/'ffmpeg';encoder.write_text('#!/usr/bin/python3\nimport sys\nsys.stdin.buffer.read()\nsys.stdout.buffer.write(b"synthetic-ts")\n');encoder.chmod(0o700)
    backend=Path(__file__).resolve().parents[1];read='r'*43;start='t'*43;stop='s'*43
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_AGENT_LOCAL_UI_PORT=str(ui_port),NEWSRS_AGENT_HLS_STATUS_TOKEN=read,NEWSRS_AGENT_HLS_START_TOKEN=start,NEWSRS_AGENT_HLS_STOP_TOKEN=stop)
    bootstrap="import newsrs.obs_hls_runtime as h; h.verify_ffmpeg=lambda path: True; import uvicorn; uvicorn.run('newsrs.main:app',host='127.0.0.1',port="+str(ui_port)+",proxy_headers=False)"
    commands=[[sys.executable,'-c',bootstrap],[sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(agent_port),'--no-proxy-headers']]
    processes=[subprocess.Popen(cmd,cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) for cmd in commands]
    def call_ui(path,method='GET',value=None):
        data=json.dumps(value).encode() if value is not None else (b'' if method=='POST' else None)
        with urlopen(Request(f'http://127.0.0.1:{ui_port}{path}',data=data,headers={'Content-Type':'application/json'},method=method),timeout=40) as response:return json.load(response)
    try:
        for p,path,headers in [(ui_port,'/api/v1/health',{}),(agent_port,'/api/v1/hls-bridge/status',{'Authorization':'Bearer '+read})]:
            for _ in range(150):
                if any(proc.poll() is not None for proc in processes):raise AssertionError('Service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{p}{path}',headers=headers),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),'NEWSRS_AGENT_HLS_STATUS_TOKEN':read,'NEWSRS_AGENT_HLS_START_TOKEN':start,'NEWSRS_AGENT_HLS_STOP_TOKEN':stop,'NEWSRS_MCP_ALLOWED_SCOPES':'HLS_STATUS,HLS_START,HLS_STOP'})
        async def invoke(mcp,name,arguments):
            result=await mcp.call_tool(name,arguments)
            assert not result.is_error,result
            return result.structured_content
        async def scenario():
            async with Client(params) as mcp:
                status=await invoke(mcp,'get_hls_bridge_status',{});assert status['status']=='stopped'
                request={'request_id':str(uuid4()),'action':'start','epoch':status['epoch'],'start':{'allow_local_clients':True,'ffmpeg_path':str(encoder)}}
                pending=await invoke(mcp,'request_hls_start',{'request':request});assert pending['status']=='pending'
                assert call_ui('/api/v1/obs/hls-bridge')['status']=='stopped'
                assert call_ui('/api/v1/agent-hls-control/requests/'+request['request_id']+'/accept','POST')['status']=='approved'
                done=await invoke(mcp,'execute_hls_start',{'request_id':request['request_id']});assert done['status']=='completed' and done['result']=='applied'
                assert await invoke(mcp,'execute_hls_start',{'request_id':request['request_id']})==done
                status=await invoke(mcp,'get_hls_bridge_status',{});assert status['status']=='running'
                assert call_ui('/api/v1/agent-hls-control/settings/stop','PUT',{'mode':'direct','expected_revision':0})['mode']=='direct'
                stop_request={'request_id':str(uuid4()),'action':'stop','epoch':status['epoch']}
                assert (await invoke(mcp,'request_hls_stop',{'request':stop_request}))['status']=='approved'
                result=await invoke(mcp,'execute_hls_stop',{'request_id':stop_request['request_id']});assert result['result']=='applied'
                assert (await invoke(mcp,'get_hls_control_request',{'request_id':stop_request['request_id']}))==result
                assert (await invoke(mcp,'get_hls_bridge_status',{}))['status']=='stopped'
        asyncio.run(scenario())
    finally:
        for proc in processes:proc.terminate()
        for proc in processes:proc.wait(timeout=10)
        engine.dispose()

def test_lost_dispatch_reply_does_not_repeat_action(tmp_path,monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from test_agent_audio_api import client,auth
    _,engine=setup(tmp_path,monkeypatch);token='s'*43
    monkeypatch.setenv('NEWSRS_AGENT_HLS_STOP_TOKEN',token);monkeypatch.setenv('NEWSRS_AGENT_LOCAL_UI_PORT','18765')
    run(engine,hls.set_policy,'stop','direct',0)
    ui=TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234));agent=client();calls=[]
    monkeypatch.setattr(hls.manager,'agent_apply_if_current',lambda **kwargs:calls.append(kwargs) or {'status':'stopped','port':None})
    original=httpx.Client
    def lost(request):
        assert ui.post(request.url.path).status_code==200
        raise httpx.ReadError('synthetic dropped reply',request=request)
    def factory(**kwargs):kwargs['transport']=httpx.MockTransport(lost);return original(**kwargs)
    monkeypatch.setattr(httpx,'Client',factory)
    data=proposal().model_dump(mode='json');identifier=data['request_id'];headers=auth(token)
    try:
        assert agent.post('/api/v1/hls-control/requests',headers=headers,json=data).json()['status']=='approved'
        response=agent.post('/api/v1/hls-control/execute',headers=headers,json={'action':'stop','request_id':identifier})
        assert response.json()['status']=='completed' and response.json()['result']=='applied' and len(calls)==1
        assert agent.post('/api/v1/hls-control/execute',headers=headers,json={'action':'stop','request_id':identifier}).json()==response.json() and len(calls)==1
    finally:engine.dispose()
