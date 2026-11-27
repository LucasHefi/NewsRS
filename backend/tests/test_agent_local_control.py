from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.backup_bundle import create_backup,restore_backup

READ='R'*43
WRITE='C'*43

def setup(tmp_path,monkeypatch):
    db,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_LOCAL_CONTROL_TOKEN',WRITE)
    artifact=make_track(tmp_path,queue,spec,'local-command');ui.post(f'/api/v1/tracks/{artifact}/decisions',json={'decision':'approved','expected_sequence':0})
    entry=ui.post('/api/v1/playlist/entries',json={'artifact_id':artifact,'expected_revision':0}).json()['entries'][0]['id']
    token=ui.post('/api/v1/playback/lease/acquire').json()['token'];sample={'player_id':str(uuid4()),'phase':'playing','entry_id':entry,'transition':1,'position_seconds':0.0,'duration_seconds':10.0}
    assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'entry_id':entry,'local_player':sample}).status_code==200
    return db,engine,ui,client(),token,sample

def payload(agent,action='pause',**kwargs):
    result=agent.get('/api/v1/playback/local-control/context',headers=auth(READ));assert result.status_code==200
    c=result.json();return {'request_id':str(uuid4()),'action':action,**{k:c[k] for k in ('player_id','entry_id','phase','transition','playlist_revision','rules_revision')},**kwargs}

def heartbeat(ui,token,sample):
    return ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'entry_id':sample['entry_id'] if sample['phase']=='playing' else None,'local_player':sample})

def test_review_delivery_ack_replay_and_scopes(tmp_path,monkeypatch):
    db,engine,ui,agent,token,sample=setup(tmp_path,monkeypatch)
    try:
        data=payload(agent);url='/api/v1/playback/local-control/requests';assert agent.post(url,headers=auth(READ),json=data).status_code==403
        first=agent.post(url,headers=auth(WRITE),json=data);assert first.status_code==200 and first.json()['status']=='pending'
        local=ui.get('/api/v1/agent-local-control/requests/'+data['request_id']);assert local.status_code==200 and local.json()['status']=='pending' and local.headers['cache-control']=='private, no-store'
        assert ui.get('/api/v1/agent-local-control/requests/not-a-uuid').status_code==422
        assert ui.get('/api/v1/agent-local-control/requests/'+str(uuid4())).status_code==404
        assert heartbeat(ui,token,sample).json().get('command') is None
        target='/api/v1/agent-local-control/requests/'+data['request_id'];assert ui.post(target+'/accept').json()['status']=='ready'
        assert ui.get(target).json()['status']=='ready'
        with ThreadPoolExecutor(max_workers=2) as pool:replies=list(pool.map(lambda _:heartbeat(ui,token,sample).json(),range(2)))
        commands=[x['command'] for x in replies if 'command' in x];assert len(commands)==1
        command=commands[0];assert command['request_id']==data['request_id']
        assert ui.post(target+'/ack',json={'claim':'x'*43,'result':'applied'}).status_code==409
        result=ui.post(target+'/ack',json={'claim':command['claim'],'result':'applied'});assert result.json()['status']=='completed'
        assert 'claim_hash' not in result.text and command['claim'] not in result.text
        assert agent.post(url,headers=auth(WRITE),json=data).json()==result.json()
        assert agent.get(url+'/'+data['request_id'],headers=auth(READ)).json()==result.json()
    finally:engine.dispose()

def test_changed_state_expiry_and_restore(tmp_path,monkeypatch):
    db,engine,ui,agent,token,sample=setup(tmp_path,monkeypatch)
    try:
        data=payload(agent);assert agent.post('/api/v1/playback/local-control/requests',headers=auth(WRITE),json=data).status_code==200
        sample.update(phase='paused',transition=2);assert heartbeat(ui,token,sample).status_code==200
        target='/api/v1/agent-local-control/requests/'+data['request_id'];assert ui.post(target+'/accept').status_code==409
        assert ui.post(target+'/reject').json()['status']=='rejected'
        assert ui.put('/api/v1/agent-local-control/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        resume=payload(agent,'resume');assert agent.post('/api/v1/playback/local-control/requests',headers=auth(WRITE),json=resume).json()['status']=='ready'
        command=heartbeat(ui,token,sample).json()['command']
        archive=tmp_path/'control.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.get('/api/v1/playback/local-control/requests/'+resume['request_id'],headers=auth(READ)).json()['status']=='uncertain'
        assert ui.post('/api/v1/agent-local-control/requests/'+resume['request_id']+'/ack',json={'claim':command['claim'],'result':'applied'}).status_code==409
    finally:engine.dispose()

def test_real_mcp_request_and_recovery(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    db,engine,ui,agent,token,sample=setup(tmp_path,monkeypatch)
    assert ui.put('/api/v1/agent-local-control/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    data=payload(agent)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_local_control
original=agent_local_control.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_local_control.submit=delayed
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
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/playback/local-control/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_PLAYBACK_READ_TOKEN':READ,
            'NEWSRS_AGENT_LOCAL_CONTROL_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'PLAYBACK_READ,LOCAL_CONTROL'})
        async def exercise():
            async with Client(params) as mcp:
                context=await mcp.call_tool('get_local_control_context',{});assert not context.is_error and context.structured_content['player_id']==sample['player_id']
                pending=asyncio.create_task(mcp.call_tool('request_local_control',{'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Request did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_local_control_request',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['status']=='ready'
                repeat=await mcp.call_tool('request_local_control',{'request':data})
                assert not repeat.is_error and repeat.structured_content==result.structured_content
                command=heartbeat(ui,token,sample).json()['command']
                done=ui.post('/api/v1/agent-local-control/requests/'+data['request_id']+'/ack',json={'claim':command['claim'],'result':'applied'}).json()
                observed=await mcp.call_tool('get_local_control_request',{'request_id':data['request_id']})
                assert observed.structured_content==done and done['status']=='completed'
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and WRITE not in out+err and token not in out+err

def test_expiry_uncertain_single_inflight_and_policy(tmp_path,monkeypatch):
    db,engine,ui,agent,token,sample=setup(tmp_path,monkeypatch)
    try:
        assert ui.put('/api/v1/agent-local-control/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        first=payload(agent);second=payload(agent)
        for item in (first,second):assert agent.post('/api/v1/playback/local-control/requests',headers=auth(WRITE),json=item).json()['status']=='ready'
        command=heartbeat(ui,token,sample).json()['command'];assert command['request_id']==first['request_id']
        assert 'command' not in heartbeat(ui,token,sample).json()
        monkeypatch.setattr('newsrs.agent_local_control.UNCERTAIN',0)
        # Unknown execution invalidates queued commands instead of risking a duplicate or reordered action.
        assert 'command' not in heartbeat(ui,token,sample).json()
        monkeypatch.setattr('newsrs.agent_local_control.UNCERTAIN',30)
        assert agent.get('/api/v1/playback/local-control/requests/'+first['request_id'],headers=auth(READ)).json()['status']=='uncertain'
        assert agent.get('/api/v1/playback/local-control/requests/'+second['request_id'],headers=auth(READ)).json()['status']=='expired'
        fresh=payload(agent);assert agent.post('/api/v1/playback/local-control/requests',headers=auth(WRITE),json=fresh).json()['status']=='ready'
        command2=heartbeat(ui,token,sample).json()['command'];assert command2['request_id']==fresh['request_id']
        assert ui.post('/api/v1/agent-local-control/requests/'+fresh['request_id']+'/ack',json={'claim':command2['claim'],'result':'unavailable'}).json()['status']=='failed'
        later=payload(agent);assert agent.post('/api/v1/playback/local-control/requests',headers=auth(WRITE),json=later).json()['status']=='ready'
        assert ui.put('/api/v1/agent-local-control/settings',json={'mode':'review','expected_revision':1}).status_code==200
        assert agent.get('/api/v1/playback/local-control/requests/'+later['request_id'],headers=auth(READ)).json()['status']=='expired'
        assert 'command' not in heartbeat(ui,token,sample).json()
    finally:engine.dispose()

def test_restore_0074_and_cancel_unexecuted(tmp_path,monkeypatch):
    db,engine,ui,agent,token,sample=setup(tmp_path,monkeypatch)
    data=payload(agent);assert agent.post('/api/v1/playback/local-control/requests',headers=auth(WRITE),json=data).status_code==200
    archive=tmp_path/'new.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    assert agent.get('/api/v1/playback/local-control/requests/'+data['request_id'],headers=auth(READ)).json()['status']=='expired'
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path));engine.dispose()
    with sqlite3.connect(db) as c:
        c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy');c.execute('DROP TABLE agent_local_start_requests')
        c.execute('DROP TABLE idle_player_presence')
        c.execute('DROP TABLE idle_player_epoch')
        c.execute('DROP TABLE agent_local_control_requests');c.execute('DROP TABLE agent_local_control_policy')
        c.execute('ALTER TABLE local_player_report DROP COLUMN buffering');c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0074_local_player_report'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0074_local_player_report');restore_backup(archive,tmp_path/'restored-old')
    with sqlite3.connect(tmp_path/'restored-old'/'newsrs.sqlite3') as c:
        assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert c.execute('SELECT count(*) FROM agent_local_control_requests').fetchone()[0]==0
