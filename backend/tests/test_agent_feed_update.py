from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

import pytest
from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from test_agent_audio_api import client, auth
from test_job_queue import fixture_queue

READ='n'*43
WRITE='W'*43

def setup(tmp_path,monkeypatch):
    db,engine,_,_,ordinary,feed,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_FEEDS_WRITE_TOKEN',WRITE)
    return db,engine,ordinary,client(),feed

def request(ctx, **kwargs):
    return {'request_id':str(uuid4()),'expected_version':ctx['version'],'expected_rule_revision':ctx['rule_revision'],
            'title':ctx['title']+' upraveno','url':ctx['url'],'enabled':ctx['enabled'],
            'refresh_interval_minutes':ctx['refresh_interval_minutes'],**kwargs}

def test_review_scopes_stale_versions_and_replay(tmp_path,monkeypatch):
    _,engine,ordinary,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}"; context=path+'/configuration'; url=path+'/update-requests'
        assert agent.get(context,headers=auth(WRITE)).status_code==403
        assert agent.post(url,headers=auth(READ),json={}).status_code==403
        ctx=agent.get(context,headers=auth(READ)).json(); assert ctx['version']==0 and ctx['rule_revision']==0
        data=request(ctx); created=agent.post(url,headers=auth(WRITE),json=data)
        assert created.status_code==200 and created.json()['status']=='pending'
        assert agent.post(url,headers=auth(WRITE),json=data).json()==created.json()
        assert agent.post(url,headers=auth(WRITE),json={**data,'title':'jiné'}).status_code==409
        ui='/api/v1/agent-feed-updates/requests/'+data['request_id']
        assert ordinary.post(ui+'/accept').json()['status']=='accepted'
        updated=agent.get(context,headers=auth(READ)).json();assert updated['version']==1 and updated['title']==data['title']
        assert ordinary.post(ui+'/accept').json()['result_version']==1
        assert agent.post(url,headers=auth(WRITE),json=data).json()['result_version']==1
        # UI changes and changes back still advance the version twice.
        stale=request(updated)
        assert agent.post(url,headers=auth(WRITE),json=stale).status_code==200
        assert ordinary.patch(path,json={'title':'změna uživatele'}).status_code==200
        assert ordinary.patch(path,json={'title':updated['title']}).status_code==200
        assert agent.get(context,headers=auth(READ)).json()['version']==3
        assert ordinary.post('/api/v1/agent-feed-updates/requests/'+stale['request_id']+'/accept').status_code==409
        assert ordinary.post('/api/v1/agent-feed-updates/requests/'+stale['request_id']+'/reject').json()['status']=='rejected'
        # Rule changes invalidate an otherwise matching source version.
        fresh=agent.get(context,headers=auth(READ)).json(); rule_req=request(fresh)
        assert agent.post(url,headers=auth(WRITE),json=rule_req).status_code==200
        assert ordinary.put(path+'/selection-rule',json={'enabled':True,'terms':[],'max_age_hours':24,'expected_revision':0}).status_code==200
        assert ordinary.post('/api/v1/agent-feed-updates/requests/'+rule_req['request_id']+'/accept').status_code==409
        assert agent.post(url,headers=auth(WRITE),json=request(fresh)).status_code==409
    finally:engine.dispose()

def test_direct_races_noop_policy_and_backup(tmp_path,monkeypatch):
    db,engine,ordinary,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}"; url=path+'/update-requests'; ctx=agent.get(path+'/configuration',headers=auth(READ)).json()
        assert ordinary.put('/api/v1/agent-feed-updates/settings',json={'mode':'direct','expected_revision':0}).json()['revision']==1
        data=request(ctx,enabled=False,refresh_interval_minutes=30)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies=list(pool.map(lambda _:agent.post(url,headers=auth(WRITE),json=data),range(2)))
        assert all(r.status_code==200 for r in replies) and replies[0].json()==replies[1].json()
        assert replies[0].json()['result_version']==1 and replies[0].json()['status']=='accepted'
        actual=agent.get(path+'/configuration',headers=auth(READ)).json(); assert not actual['enabled'] and actual['refresh_interval_minutes']==30
        same=request(actual,title=actual['title'])
        assert agent.post(url,headers=auth(WRITE),json=same).json()['result_version']==1
        assert agent.post(url,headers=auth(WRITE),json=request(ctx)).status_code==409
        archive=tmp_path/'feed-update.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        assert agent.get('/api/v1/feed-update-requests/'+data['request_id'],headers=auth(READ)).json()==replies[0].json()
        assert agent.post(url,headers=auth(WRITE),json=data).json()==replies[0].json()
    finally:engine.dispose()

def test_update_url_validation_policy_change_and_older_restore(tmp_path,monkeypatch):
    db,engine,ordinary,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";url=path+'/update-requests';ctx=agent.get(path+'/configuration',headers=auth(READ)).json()
        # This fixture has articles, so the ordinary URL protection applies to agent proposals.
        data=request(ctx,url='https://example.org/other')
        assert agent.post(url,headers=auth(WRITE),json=data).json()['status']=='pending'
        target='/api/v1/agent-feed-updates/requests/'+data['request_id']
        assert ordinary.post(target+'/accept').status_code==409
        assert ordinary.put('/api/v1/agent-feed-updates/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        assert ordinary.post(target+'/accept').status_code==409
        assert ordinary.post(target+'/reject').status_code==200
        assert agent.post(url,headers=auth(WRITE),json={**request(ctx),'url':'https://user:pass@example.org'}).status_code==422
        with sqlite3.connect(db) as c:
            c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy');c.execute('DROP TABLE agent_local_start_requests')
            c.execute('DROP TABLE idle_player_presence')
            c.execute('DROP TABLE idle_player_epoch')
            c.execute('DROP TABLE agent_local_control_requests')
            c.execute('DROP TABLE agent_local_control_policy')
            c.execute('DROP TABLE local_player_report')
            c.execute('DROP TABLE agent_feed_conflict_requests')
            c.execute('DROP TABLE agent_feed_conflict_policy')
            c.execute('DROP TABLE agent_opml_requests')
            c.execute('DROP TABLE agent_opml_policy')
            c.execute('DROP TABLE agent_feed_delete_requests')
            c.execute('DROP TABLE agent_feed_delete_policy')
            c.execute('DROP TABLE agent_feed_refresh_requests')
            c.execute('DROP TABLE agent_feed_refresh_policy')
            c.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_memory_percent')
            c.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_percent')
            c.execute('DROP TABLE agent_prompt_imports')
            c.execute('DROP TABLE agent_feed_rule_requests')
            c.execute('DROP TABLE agent_feed_rule_policy')
            c.execute('DROP TABLE agent_feed_update_requests');c.execute('DROP TABLE agent_feed_update_policy')
            c.execute('DROP TRIGGER feed_configuration_version_changed');c.execute('DROP TABLE feed_configuration_versions')
            c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0065_agent_feed_creations'")
        engine.dispose();archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0065_agent_feed_creations')
        restored=tmp_path/'restored';restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as c:
            assert c.execute('SELECT count(*) FROM agent_feed_update_requests').fetchone()[0]==0
    finally:engine.dispose()

def test_real_mcp_interrupted_direct_update(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,ordinary,_,feed=setup(tmp_path,monkeypatch)
    assert ordinary.put('/api/v1/agent-feed-updates/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_feed_update
original=agent_feed_update.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_feed_update.submit=delayed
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
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/feeds',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_NEWS_TOKEN':READ,
            'NEWSRS_AGENT_FEEDS_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS,FEEDS_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                policy=await mcp.call_tool('get_feed_update_policy',{});assert policy.structured_content['mode']=='direct'
                ctx=await mcp.call_tool('get_feed_configuration',{'feed_id':feed['id']});assert not ctx.is_error
                data=request(ctx.structured_content)
                pending=asyncio.create_task(mcp.call_tool('request_feed_update',{'feed_id':feed['id'],'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Update did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_feed_update_request',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['status']=='accepted' and result.structured_content['result_version']==1
                again=await mcp.call_tool('request_feed_update',{'feed_id':feed['id'],'request':data})
                assert not again.is_error and again.structured_content==result.structured_content
                state=await mcp.call_tool('get_feed_configuration',{'feed_id':feed['id']})
                assert state.structured_content['version']==1 and state.structured_content['title']==data['title']
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and WRITE not in out+err

def test_review_atomic_failure_and_invalid_backup(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    db,engine,ordinary,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";ctx=agent.get(path+'/configuration',headers=auth(READ)).json();data=request(ctx)
        assert agent.post(path+'/update-requests',headers=auth(WRITE),json=data).status_code==200
        with sqlite3.connect(db) as c:
            c.execute("CREATE TRIGGER fail_feed_accept BEFORE UPDATE OF status ON agent_feed_update_requests BEGIN SELECT RAISE(ABORT,'failure'); END")
        failure=TestClient(ordinary.app,raise_server_exceptions=False)
        target='/api/v1/agent-feed-updates/requests/'+data['request_id']
        assert failure.post(target+'/accept').status_code==500
        assert agent.get(path+'/configuration',headers=auth(READ)).json()['version']==0
        assert agent.get('/api/v1/feed-update-requests/'+data['request_id'],headers=auth(READ)).json()['status']=='pending'
        with sqlite3.connect(db) as c:c.execute('DROP TRIGGER fail_feed_accept')
        assert ordinary.post(target+'/accept').json()['result_version']==1
        with sqlite3.connect(db) as c:c.execute("UPDATE agent_feed_update_requests SET title='   ' WHERE id=?",(data['request_id'],))
        with pytest.raises(BackupError,match='změn zdrojů'):create_backup(tmp_path,tmp_path/'bad.zip')
    finally:engine.dispose()
