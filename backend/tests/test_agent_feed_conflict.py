from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from test_feed_conflicts import setup
from test_agent_audio_api import client as agent_client,auth
from newsrs.backup_bundle import create_backup,restore_backup

READ='n'*43
WRITE='c'*43

def prepare(setup,monkeypatch):
    ui,feed,current,calls,db=setup
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_FEED_CONFLICT_WRITE_TOKEN',WRITE)
    path='/api/v1/feeds/'+feed['id'];assert ui.post(path+'/refresh').json()['conflicts']==1
    conflict=ui.get(path+'/conflicts').json()['items'][0];agent=agent_client()
    url=path+'/conflicts/'+conflict['id']
    response=agent.get(url+'/action-context',headers=auth(READ));assert response.status_code==200
    return ui,agent,db,feed,conflict,url,response.json()

def request(ctx,action,**kwargs):
    return {'request_id':str(uuid4()),'action':action,'expected_token':ctx['token'],**kwargs}

def test_skip_reopen_stale_idempotent_and_rollback(setup,monkeypatch,tmp_path):
    ui,agent,db,feed,conflict,url,ctx=prepare(setup,monkeypatch)
    data=request(ctx,'skip')
    assert agent.post(url+'/requests',headers=auth(READ),json=data).status_code==403
    first=agent.post(url+'/requests',headers=auth(WRITE),json=data);assert first.status_code==200 and first.json()['status']=='pending'
    assert agent.post(url+'/requests',headers=auth(WRITE),json=data).json()==first.json()
    target='/api/v1/agent-feed-conflicts/requests/'+data['request_id']
    with sqlite3.connect(db) as c:c.execute("CREATE TRIGGER fail_conflict_accept BEFORE UPDATE OF status ON agent_feed_conflict_requests BEGIN SELECT RAISE(ABORT,'failure'); END")
    assert TestClient(ui.app,raise_server_exceptions=False).post(target+'/accept').status_code==500
    assert len(ui.get('/api/v1/feeds/'+feed['id']+'/conflicts').json()['items'])==1
    with sqlite3.connect(db) as c:c.execute('DROP TRIGGER fail_conflict_accept')
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:ui.post(target+'/accept'),range(2)))
    assert all(x.status_code==200 for x in results) and results[0].json()==results[1].json() and results[0].json()['result']['state']=='skipped'
    assert agent.get('/api/v1/feed-conflict-requests/'+data['request_id'],headers=auth(READ)).json()==results[0].json()
    assert agent.post(url+'/requests',headers=auth(WRITE),json=data).json()==results[0].json()
    fresh=agent.get(url+'/action-context',headers=auth(READ)).json();reopen=request(fresh,'reopen')
    assert agent.post(url+'/requests',headers=auth(WRITE),json=reopen).status_code==200
    assert ui.post('/api/v1/agent-feed-conflicts/requests/'+reopen['request_id']+'/accept').json()['result']['state']=='pending'
    assert agent.post(url+'/requests',headers=auth(WRITE),json=request(ctx,'skip')).status_code==409
    archive=tmp_path/'review.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
    assert agent.get('/api/v1/feed-conflict-requests/'+data['request_id'],headers=auth(READ)).json()==results[0].json()

def test_assign_checks_revision_and_preserves_result(setup,monkeypatch,tmp_path):
    ui,agent,db,feed,conflict,url,ctx=prepare(setup,monkeypatch)
    candidate=conflict['snapshot']['candidates'][0]
    data=request(ctx,'assign',article_id=candidate['id'],expected_revision_id=candidate['revision_id'])
    pending=agent.post(url+'/requests',headers=auth(WRITE),json=data);assert pending.status_code==200
    assert pending.json()['comparison']['assignment_proposal']['available']
    done=ui.post('/api/v1/agent-feed-conflicts/requests/'+data['request_id']+'/accept')
    assert done.status_code==200 and done.json()['result']['article_id']==candidate['id']
    assert done.json()['result']['state']=='assigned'
    assert agent.post(url+'/requests',headers=auth(WRITE),json=data).json()==done.json()
    archive=tmp_path/'assigned.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'assigned-restored')
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'assigned-restored'))
    assert agent.get('/api/v1/feed-conflict-requests/'+data['request_id'],headers=auth(READ)).json()==done.json()

def test_source_changes_invalidate_pending(setup,monkeypatch):
    ui,agent,db,feed,conflict,url,ctx=prepare(setup,monkeypatch);data=request(ctx,'skip')
    assert agent.post(url+'/requests',headers=auth(WRITE),json=data).status_code==200
    path='/api/v1/feeds/'+feed['id'];ui.patch(path,json={'title':'Jiný'});ui.patch(path,json={'title':feed['title']})
    assert ui.post('/api/v1/agent-feed-conflicts/requests/'+data['request_id']+'/accept').status_code==409

def test_create_from_ambiguous_new_item(setup,monkeypatch):
    ui,feed,current,_,db=setup
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_FEED_CONFLICT_WRITE_TOKEN',WRITE);agent=agent_client()
    current['body']=b'<rss><channel><item><guid>new</guid><title>Varianta A</title></item><item><guid>new</guid><title>Varianta B</title></item></channel></rss>'
    path='/api/v1/feeds/'+feed['id'];assert ui.post(path+'/refresh').json()['conflicts']==2
    item=ui.get(path+'/conflicts').json()['items'][0];url=path+'/conflicts/'+item['id']
    ctx=agent.get(url+'/action-context',headers=auth(READ)).json();assert ctx['creation_available']
    data=request(ctx,'create');assert agent.post(url+'/requests',headers=auth(WRITE),json=data).status_code==200
    result=ui.post('/api/v1/agent-feed-conflicts/requests/'+data['request_id']+'/accept')
    assert result.status_code==200 and result.json()['result']['state']=='assigned'
    article=ui.get('/api/v1/articles',params={'article_id':result.json()['result']['article_id']}).json()[0]
    assert article['decision'] is None

def test_real_mcp_recovers_direct_request(setup,monkeypatch,tmp_path):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    ui,agent,db,feed,conflict,url,ctx=prepare(setup,monkeypatch)
    assert ui.put('/api/v1/agent-feed-conflicts/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    data=request(ctx,'skip')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_feed_conflict
original=agent_feed_conflict.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_feed_conflict.submit=delayed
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
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/feed-conflict-policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_NEWS_TOKEN':READ,
            'NEWSRS_AGENT_FEED_CONFLICT_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS,FEED_CONFLICT_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                assert (await mcp.call_tool('get_feed_conflict_policy',{})).structured_content=={'revision':1,'mode':'direct'}
                current=await mcp.call_tool('get_feed_conflict_action_context',{'feed_id':feed['id'],'conflict_id':conflict['id']})
                assert current.structured_content['token']==data['expected_token']
                pending=asyncio.create_task(mcp.call_tool('request_feed_conflict_action',{'feed_id':feed['id'],'conflict_id':conflict['id'],'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Request did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_feed_conflict_request',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['status']=='accepted'
                repeat=await mcp.call_tool('request_feed_conflict_action',{'feed_id':feed['id'],'conflict_id':conflict['id'],'request':data})
                assert not repeat.is_error and repeat.structured_content==result.structured_content
        asyncio.run(exercise())
        with sqlite3.connect(db) as c:
            assert c.execute('SELECT count(*) FROM agent_feed_conflict_requests').fetchone()[0]==1
            assert c.execute('SELECT count(*) FROM feed_conflict_decisions').fetchone()[0]==1
    finally:
        process.terminate();out,err=process.communicate(timeout=10)
    assert READ not in out+err and WRITE not in out+err

def test_candidate_update_and_policy_changes_invalidate_request(setup,monkeypatch):
    ui,agent,db,feed,conflict,url,ctx=prepare(setup,monkeypatch)
    candidate=conflict['snapshot']['candidates'][0]
    data=request(ctx,'assign',article_id=candidate['id'],expected_revision_id=candidate['revision_id'])
    assert agent.post(url+'/requests',headers=auth(WRITE),json=data).status_code==200
    # A decision is part of the review context, even when the article text is unchanged.
    assert ui.post('/api/v1/articles/'+candidate['id']+'/decision',json={'decision':'selected'}).status_code==200
    target='/api/v1/agent-feed-conflicts/requests/'+data['request_id']
    assert ui.post(target+'/accept').status_code==409
    assert ui.post(target+'/reject').status_code==200
    current=agent.get(url+'/action-context',headers=auth(READ)).json();new=request(current,'skip')
    assert agent.post(url+'/requests',headers=auth(WRITE),json=new).status_code==200
    assert ui.put('/api/v1/agent-feed-conflicts/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    assert ui.post('/api/v1/agent-feed-conflicts/requests/'+new['request_id']+'/accept').status_code==409

def test_restore_0072_and_reject_tampered_context(setup,monkeypatch,tmp_path):
    from newsrs.backup_bundle import BackupError
    ui,agent,db,feed,conflict,url,ctx=prepare(setup,monkeypatch);data=request(ctx,'skip')
    assert agent.post(url+'/requests',headers=auth(WRITE),json=data).status_code==200
    with sqlite3.connect(db) as c:c.execute("UPDATE agent_feed_conflict_requests SET context_json='{}' WHERE id=?",(data['request_id'],))
    with pytest.raises(BackupError,match='sporných'):create_backup(tmp_path,tmp_path/'bad.zip')
    with sqlite3.connect(db) as c:
        c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy');c.execute('DROP TABLE agent_local_start_requests')
        c.execute('DROP TABLE idle_player_presence')
        c.execute('DROP TABLE idle_player_epoch')
        c.execute('DROP TABLE agent_local_control_requests')
        c.execute('DROP TABLE agent_local_control_policy')
        c.execute('DROP TABLE local_player_report')
        c.execute('DROP TABLE agent_feed_conflict_requests');c.execute('DROP TABLE agent_feed_conflict_policy')
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0072_agent_opml'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0072_agent_opml');restore_backup(archive,tmp_path/'old-restored')
    with sqlite3.connect(tmp_path/'old-restored'/'newsrs.sqlite3') as c:
        assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert c.execute('SELECT count(*) FROM agent_feed_conflict_requests').fetchone()[0]==0
