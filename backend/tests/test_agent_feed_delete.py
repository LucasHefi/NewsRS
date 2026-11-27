from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from test_agent_feed_rule import setup,READ,FEEDS
from test_agent_audio_api import auth
DELETE='D'*43

def new_feed(ordinary):
    response=ordinary.post('/api/v1/feeds',json={'title':'Prázdný zdroj','url':'https://example.org/empty.xml'})
    assert response.status_code==201
    return response.json()
def proposal(agent,feed):
    ctx=agent.get('/api/v1/feeds/'+feed['id']+'/configuration',headers=auth(READ)).json()
    return {'request_id':str(uuid4()),'expected_version':ctx['version'],'expected_rule_revision':ctx['rule_revision']}

def test_review_delete_retains_receipt_and_blocks_article_source(tmp_path,monkeypatch):
    db,engine,ordinary,agent,existing=setup(tmp_path,monkeypatch);monkeypatch.setenv('NEWSRS_AGENT_FEED_DELETE_TOKEN',DELETE)
    try:
        feed=new_feed(ordinary);data=proposal(agent,feed);path='/api/v1/feeds/'+feed['id']+'/delete-requests'
        assert agent.post(path,headers=auth(FEEDS),json=data).status_code==403
        first=agent.post(path,headers=auth(DELETE),json=data);assert first.status_code==200 and first.json()['status']=='pending'
        assert first.json()['snapshot']['title']==feed['title']
        assert agent.post(path,headers=auth(DELETE),json=data).json()==first.json()
        target='/api/v1/agent-feed-deletes/requests/'+data['request_id']
        with sqlite3.connect(db) as c:c.execute("CREATE TRIGGER fail_delete_accept BEFORE UPDATE OF status ON agent_feed_delete_requests BEGIN SELECT RAISE(ABORT,'failure'); END")
        unsafe=TestClient(ordinary.app,raise_server_exceptions=False)
        assert unsafe.post(target+'/accept').status_code==500
        assert ordinary.get('/api/v1/agent-feed-updates/sources/'+feed['id']).status_code==200
        with sqlite3.connect(db) as c:c.execute('DROP TRIGGER fail_delete_accept')
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda _:ordinary.post(target+'/accept'),range(2)))
        assert all(r.status_code==200 for r in results) and results[0].json()==results[1].json()
        assert results[0].json()['status']=='accepted'
        assert ordinary.get('/api/v1/agent-feed-updates/sources/'+feed['id']).status_code==404
        assert agent.get('/api/v1/feed-delete-requests/'+data['request_id'],headers=auth(READ)).json()==results[0].json()
        assert agent.post(path,headers=auth(DELETE),json=data).json()==results[0].json()
        occupied=proposal(agent,existing);assert agent.post('/api/v1/feeds/'+existing['id']+'/delete-requests',headers=auth(DELETE),json=occupied).status_code==200
        assert ordinary.post('/api/v1/agent-feed-deletes/requests/'+occupied['request_id']+'/accept').status_code==409
        archive=tmp_path/'delete.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.get('/api/v1/feed-delete-requests/'+data['request_id'],headers=auth(READ)).json()==results[0].json()
    finally:engine.dispose()

def test_stale_and_direct_requests(tmp_path,monkeypatch):
    db,engine,ordinary,agent,_=setup(tmp_path,monkeypatch);monkeypatch.setenv('NEWSRS_AGENT_FEED_DELETE_TOKEN',DELETE)
    try:
        feed=new_feed(ordinary);data=proposal(agent,feed);path='/api/v1/feeds/'+feed['id'];url=path+'/delete-requests'
        assert agent.post(url,headers=auth(DELETE),json=data).status_code==200
        ordinary.patch(path,json={'title':'Jiný'});ordinary.patch(path,json={'title':feed['title']})
        assert ordinary.post('/api/v1/agent-feed-deletes/requests/'+data['request_id']+'/accept').status_code==409
        assert ordinary.put('/api/v1/agent-feed-deletes/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        current=proposal(agent,feed)
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:agent.post(url,headers=auth(DELETE),json=current),range(2)))
        assert all(r.status_code==200 for r in results) and results[0].json()==results[1].json() and results[0].json()['status']=='accepted'
        assert ordinary.get('/api/v1/agent-feed-updates/sources/'+feed['id']).status_code==404
    finally:engine.dispose()

def test_real_mcp_recovers_interrupted_direct_delete(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    db,engine,ordinary,agent,_=setup(tmp_path,monkeypatch);monkeypatch.setenv('NEWSRS_AGENT_FEED_DELETE_TOKEN',DELETE)
    feed=new_feed(ordinary);data=proposal(agent,feed)
    assert ordinary.put('/api/v1/agent-feed-deletes/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_feed_delete
original=agent_feed_delete.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_feed_delete.submit=delayed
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
            'NEWSRS_AGENT_FEED_DELETE_TOKEN':DELETE,'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS,FEED_DELETE'})
        async def exercise():
            async with Client(params) as mcp:
                assert (await mcp.call_tool('get_feed_delete_policy',{})).structured_content=={'revision':1,'mode':'direct'}
                pending=asyncio.create_task(mcp.call_tool('request_feed_delete',{'feed_id':feed['id'],'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Request did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_feed_delete_request',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['status']=='accepted'
                repeat=await mcp.call_tool('request_feed_delete',{'feed_id':feed['id'],'request':data})
                assert not repeat.is_error and repeat.structured_content==result.structured_content
        asyncio.run(exercise())
        with sqlite3.connect(db) as c:
            assert c.execute('SELECT count(*) FROM agent_feed_delete_requests').fetchone()[0]==1
            assert c.execute('SELECT count(*) FROM feeds WHERE id=?',(feed['id'],)).fetchone()[0]==0
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and DELETE not in out+err

def test_previous_backup_and_tampered_receipt(tmp_path,monkeypatch):
    db,engine,ordinary,agent,_=setup(tmp_path,monkeypatch);monkeypatch.setenv('NEWSRS_AGENT_FEED_DELETE_TOKEN',DELETE)
    try:
        feed=new_feed(ordinary);data=proposal(agent,feed)
        assert agent.post('/api/v1/feeds/'+feed['id']+'/delete-requests',headers=auth(DELETE),json=data).status_code==200
        with sqlite3.connect(db) as c:c.execute("UPDATE agent_feed_delete_requests SET snapshot_json='{}' WHERE id=?",(data['request_id'],))
        with pytest.raises(BackupError,match='odstranění'):create_backup(tmp_path,tmp_path/'bad.zip')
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
            c.execute('DROP TABLE agent_feed_delete_requests');c.execute('DROP TABLE agent_feed_delete_policy')
            c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0070_agent_feed_refresh'")
        engine.dispose();archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0070_agent_feed_refresh');restore_backup(archive,tmp_path/'restored-old')
        with sqlite3.connect(tmp_path/'restored-old'/'newsrs.sqlite3') as c:
            assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
            assert c.execute('SELECT count(*) FROM agent_feed_delete_requests').fetchone()[0]==0
    finally:engine.dispose()

def test_active_refresh_and_recreated_source_are_not_deleted(tmp_path,monkeypatch):
    from datetime import datetime,timedelta,timezone
    db,engine,ordinary,agent,_=setup(tmp_path,monkeypatch);monkeypatch.setenv('NEWSRS_AGENT_FEED_DELETE_TOKEN',DELETE)
    try:
        feed=new_feed(ordinary);data=proposal(agent,feed);path='/api/v1/feeds/'+feed['id'];target='/api/v1/agent-feed-deletes/requests/'+data['request_id']
        assert agent.post(path+'/delete-requests',headers=auth(DELETE),json=data).status_code==200
        with sqlite3.connect(db) as c:c.execute('UPDATE feeds SET refresh_lease_until=? WHERE id=?',((datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat(),feed['id']))
        assert ordinary.post(target+'/accept').status_code==409
        with sqlite3.connect(db) as c:c.execute('UPDATE feeds SET refresh_lease_until=NULL WHERE id=?',(feed['id'],))
        assert ordinary.delete(path).status_code==204
        with sqlite3.connect(db) as c:
            c.execute("INSERT INTO feeds(id,title,url,enabled,created_at,updated_at) VALUES(?,?,?,?,?,?)",(feed['id'],feed['title'],feed['url'],1,(datetime.now(timezone.utc)+timedelta(seconds=1)).isoformat(),datetime.now(timezone.utc).isoformat()))
        assert ordinary.post(target+'/accept').status_code==409
        assert ordinary.get('/api/v1/agent-feed-updates/sources/'+feed['id']).status_code==200
    finally:engine.dispose()
