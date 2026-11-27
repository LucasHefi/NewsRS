from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.backup_bundle import create_backup,restore_backup

READ='R'*43
WRITE='C'*43

def setup(tmp_path,monkeypatch):
    db,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_LOCAL_CONTROL_TOKEN',WRITE)
    artifact=make_track(tmp_path,queue,spec,'local-start');ui.post(f'/api/v1/tracks/{artifact}/decisions',json={'decision':'approved','expected_sequence':0})
    entry=ui.post('/api/v1/playlist/entries',json={'artifact_id':artifact,'expected_revision':0}).json()['entries'][0]['id']
    sample={'player_id':str(uuid4()),'secret':'s'*43,'transition':0};assert ui.post('/api/v1/agent-local-start/presence',json=sample).status_code==200
    return db,engine,ui,client(),entry,sample

def payload(agent,entry):
    response=agent.get('/api/v1/playback/local-start/context',headers=auth(READ));assert response.status_code==200
    ctx=response.json();return {'request_id':str(uuid4()),'entry_id':entry,**{k:ctx[k] for k in ('player_id','transition','playlist_revision','rules_revision','lease_epoch')}}

def test_review_one_shot_and_duplicate_handling(tmp_path,monkeypatch):
    db,engine,ui,agent,entry,sample=setup(tmp_path,monkeypatch)
    try:
        data=payload(agent,entry);url='/api/v1/playback/local-start/requests';assert agent.post(url,headers=auth(READ),json=data).status_code==403
        first=agent.post(url,headers=auth(WRITE),json=data);assert first.status_code==200 and first.json()['status']=='pending'
        local=ui.get('/api/v1/agent-local-start/requests/'+data['request_id']);assert local.status_code==200 and local.json()['status']=='pending' and local.headers['cache-control']=='private, no-store'
        assert ui.get('/api/v1/agent-local-start/requests/not-a-uuid').status_code==422
        assert ui.get('/api/v1/agent-local-start/requests/'+str(uuid4())).status_code==404
        assert ui.post('/api/v1/agent-local-start/presence',json=sample).json().get('command') is None
        target='/api/v1/agent-local-start/requests/'+data['request_id'];assert ui.post(target+'/accept').json()['status']=='ready'
        assert ui.get(target).json()['status']=='ready'
        with ThreadPoolExecutor(max_workers=2) as pool:responses=list(pool.map(lambda _:ui.post('/api/v1/agent-local-start/presence',json=sample).json(),range(2)))
        commands=[x['command'] for x in responses if 'command' in x];assert len(commands)==1
        assert ui.post(target+'/ack',json={'claim':'x'*43,'result':'applied'}).status_code==409
        done=ui.post(target+'/ack',json={'claim':commands[0]['claim'],'result':'unavailable'});assert done.json()['status']=='failed'
        assert agent.post(url,headers=auth(WRITE),json=data).json()==done.json()
        assert agent.get(url+'/'+data['request_id'],headers=auth(READ)).json()==done.json()
    finally:engine.dispose()

def test_competing_player_changed_state_and_policy(tmp_path,monkeypatch):
    db,engine,ui,agent,entry,sample=setup(tmp_path,monkeypatch)
    try:
        data=payload(agent,entry);url='/api/v1/playback/local-start/requests';assert agent.post(url,headers=auth(WRITE),json=data).status_code==200
        assert ui.post('/api/v1/agent-local-start/presence',json={**sample,'player_id':str(uuid4())}).status_code==409
        assert ui.post('/api/v1/agent-local-start/presence',json={**sample,'secret':'x'*43}).status_code==409
        assert ui.post('/api/v1/agent-local-start/presence',json={**sample,'transition':1}).status_code==200
        target='/api/v1/agent-local-start/requests/'+data['request_id'];assert ui.post(target+'/accept').status_code==409
        assert ui.post(target+'/reject').json()['status']=='rejected'
        fresh=payload(agent,entry);assert agent.post(url,headers=auth(WRITE),json=fresh).status_code==200
        assert ui.put('/api/v1/agent-local-control/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        assert agent.get(url+'/'+fresh['request_id'],headers=auth(READ)).json()['status']=='expired'
        # A lease owned by any cooperating player blocks idle startup.
        lease=ui.post('/api/v1/playback/lease/acquire').json()['token']
        assert agent.get('/api/v1/playback/local-start/context',headers=auth(READ)).status_code==409
        assert ui.post('/api/v1/agent-local-start/presence',json=sample).status_code==409
        ui.post('/api/v1/playback/lease/release',json={'token':lease})
    finally:engine.dispose()

def test_backup_interrupts_and_old_schema(tmp_path,monkeypatch):
    db,engine,ui,agent,entry,sample=setup(tmp_path,monkeypatch)
    try:
        assert ui.put('/api/v1/agent-local-control/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        data=payload(agent,entry);assert agent.post('/api/v1/playback/local-start/requests',headers=auth(WRITE),json=data).json()['status']=='ready'
        command=ui.post('/api/v1/agent-local-start/presence',json=sample).json()['command']
        archive=tmp_path/'new.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.get('/api/v1/playback/local-start/requests/'+data['request_id'],headers=auth(READ)).json()['status']=='uncertain'
        assert ui.post('/api/v1/agent-local-start/requests/'+data['request_id']+'/ack',json={'claim':command['claim'],'result':'applied'}).status_code==409
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as c:assert c.execute('SELECT count(*) FROM idle_player_presence').fetchone()[0]==0
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));engine.dispose()
        with sqlite3.connect(db) as c:
            c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy');c.execute('DROP TABLE agent_local_start_requests');c.execute('DROP TABLE idle_player_presence');c.execute('DROP TABLE idle_player_epoch');c.execute('ALTER TABLE local_player_report DROP COLUMN buffering');c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0075_agent_local_control'")
        old=tmp_path/'old.zip';create_backup(tmp_path,old,source_schema='0075_agent_local_control');restore_backup(old,tmp_path/'restored-old')
        with sqlite3.connect(tmp_path/'restored-old'/'newsrs.sqlite3') as c:assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
    finally:engine.dispose()

def test_intervening_lease_invalidates_proposal_even_after_release(tmp_path,monkeypatch):
    db,engine,ui,agent,entry,sample=setup(tmp_path,monkeypatch)
    try:
        data=payload(agent,entry);url='/api/v1/playback/local-start/requests'
        assert agent.post(url,headers=auth(WRITE),json=data).status_code==200
        lease=ui.post('/api/v1/playback/lease/acquire').json()['token']
        assert ui.post('/api/v1/playback/lease/release',json={'token':lease}).json()['released']
        assert ui.post('/api/v1/agent-local-start/presence',json=sample).status_code==200
        assert ui.post('/api/v1/agent-local-start/requests/'+data['request_id']+'/accept').status_code==409
    finally:engine.dispose()

def test_real_mcp_interrupted_submit_and_result(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    db,engine,ui,agent,entry,sample=setup(tmp_path,monkeypatch)
    assert ui.put('/api/v1/agent-local-control/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    data=payload(agent,entry)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_local_start
original=agent_local_start.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_local_start.submit=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/playback/local-start/context',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_PLAYBACK_READ_TOKEN':READ,
            'NEWSRS_AGENT_LOCAL_CONTROL_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'PLAYBACK_READ,LOCAL_CONTROL'})
        async def exercise():
            async with Client(params) as mcp:
                ctx=await mcp.call_tool('get_idle_player_context',{});assert not ctx.is_error and ctx.structured_content['player_id']==sample['player_id']
                pending=asyncio.create_task(mcp.call_tool('request_local_start',{'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Request did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_local_start_request',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['status']=='ready'
                repeat=await mcp.call_tool('request_local_start',{'request':data});assert not repeat.is_error and repeat.structured_content==result.structured_content
                command=ui.post('/api/v1/agent-local-start/presence',json=sample).json()['command']
                done=ui.post('/api/v1/agent-local-start/requests/'+data['request_id']+'/ack',json={'claim':command['claim'],'result':'unavailable'}).json()
                observed=await mcp.call_tool('get_local_start_request',{'request_id':data['request_id']});assert observed.structured_content==done and done['status']=='failed'
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and WRITE not in out+err and sample['secret'] not in out+err

def test_lost_start_blocks_and_invalidates_following_control(tmp_path,monkeypatch):
    db,engine,ui,agent,entry,sample=setup(tmp_path,monkeypatch)
    try:
        assert ui.put('/api/v1/agent-local-control/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        data=payload(agent,entry);assert agent.post('/api/v1/playback/local-start/requests',headers=auth(WRITE),json=data).json()['status']=='ready'
        assert ui.post('/api/v1/agent-local-start/presence',json=sample).json()['command']['request_id']==data['request_id']
        lease=ui.post('/api/v1/playback/lease/acquire').json()['token']
        active={'player_id':sample['player_id'],'phase':'playing','entry_id':entry,'transition':2,'position_seconds':0.0,'duration_seconds':10.0}
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':lease,'entry_id':entry,'local_player':active}).status_code==200
        ctx=agent.get('/api/v1/playback/local-control/context',headers=auth(READ)).json()
        follow={'request_id':str(uuid4()),'action':'pause',**{k:ctx[k] for k in ('player_id','entry_id','phase','transition','playlist_revision','rules_revision')}}
        assert agent.post('/api/v1/playback/local-control/requests',headers=auth(WRITE),json=follow).json()['status']=='ready'
        monkeypatch.setattr('newsrs.agent_local_control.UNCERTAIN',0)
        assert 'command' not in ui.post('/api/v1/playback/lease/heartbeat',json={'token':lease,'entry_id':entry,'local_player':active}).json()
        monkeypatch.setattr('newsrs.agent_local_control.UNCERTAIN',30)
        assert agent.get('/api/v1/playback/local-start/requests/'+data['request_id'],headers=auth(READ)).json()['status']=='uncertain'
        assert agent.get('/api/v1/playback/local-control/requests/'+follow['request_id'],headers=auth(READ)).json()['status']=='expired'
    finally:engine.dispose()

def test_presence_cannot_roll_back_transition(tmp_path,monkeypatch):
    db,engine,ui,agent,entry,sample=setup(tmp_path,monkeypatch)
    try:
        assert ui.post('/api/v1/agent-local-start/presence',json={**sample,'transition':3}).status_code==200
        data=payload(agent,entry);assert agent.post('/api/v1/playback/local-start/requests',headers=auth(WRITE),json=data).status_code==200
        assert ui.post('/api/v1/agent-local-start/presence',json={**sample,'transition':2}).status_code==409
        assert agent.get('/api/v1/playback/local-start/context',headers=auth(READ)).json()['transition']==3
        assert ui.post('/api/v1/agent-local-start/presence/release',json={**sample,'secret':'x'*43}).json()=={'released':False}
    finally:engine.dispose()
