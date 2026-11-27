from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from test_agent_audio_api import client,auth
from test_job_queue import fixture_queue

READ='n'*43
FEEDS='W'*43
RULES='R'*43

def setup(tmp_path,monkeypatch):
    db,engine,_,_,ordinary,feed,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_FEEDS_WRITE_TOKEN',FEEDS)
    monkeypatch.setenv('NEWSRS_AGENT_FEED_RULES_WRITE_TOKEN',RULES)
    return db,engine,ordinary,client(),feed

def proposal(ctx,**kwargs):
    return {'request_id':str(uuid4()),'expected_version':ctx['version'],'expected_rule_revision':ctx['rule_revision'],
            'enabled':True,'terms':['energie'],'max_age_hours':24,**kwargs}

def test_review_scopes_freshness_idempotency(tmp_path,monkeypatch):
    _,engine,ordinary,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";url=path+'/rule-requests';ctx=agent.get(path+'/configuration',headers=auth(READ)).json()
        data=proposal(ctx)
        assert agent.post(url,json=data).status_code==401
        assert agent.post(url,headers=auth(FEEDS),json=data).status_code==403
        assert agent.post(url,headers=auth(READ),json=data).status_code==403
        assert agent.post(url,headers={**auth(RULES),'Origin':'http://127.0.0.1'},json=data).status_code==403
        first=agent.post(url,headers=auth(RULES),json=data)
        assert first.status_code==200 and first.json()['status']=='pending'
        assert agent.post(url,headers=auth(RULES),json=data).json()==first.json()
        assert agent.post(url,headers=auth(RULES),json={**data,'enabled':False}).status_code==409
        assert ordinary.get(path+'/selection-rule').json()['revision']==0
        target='/api/v1/agent-feed-rules/requests/'+data['request_id']
        done=ordinary.post(target+'/accept');assert done.json()['status']=='accepted' and done.json()['result_revision']==1
        assert ordinary.get(path+'/selection-rule').json()['terms']==['energie']
        assert agent.get('/api/v1/feed-rule-requests/'+data['request_id'],headers=auth(READ)).json()==done.json()
        assert agent.post(url,headers=auth(RULES),json=data).json()==done.json()
        # Configuration and its reversal invalidate pending proposals.
        current=agent.get(path+'/configuration',headers=auth(READ)).json();stale=proposal(current)
        assert agent.post(url,headers=auth(RULES),json=stale).json()['status']=='pending'
        ordinary.patch(path,json={'title':'Jiný název'});ordinary.patch(path,json={'title':feed['title']})
        assert ordinary.post('/api/v1/agent-feed-rules/requests/'+stale['request_id']+'/accept').status_code==409
        assert ordinary.post('/api/v1/agent-feed-rules/requests/'+stale['request_id']+'/reject').status_code==200
        # Existing direct source-write policy does not grant direct rule-write policy.
        assert ordinary.put('/api/v1/agent-feed-updates/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        assert agent.get('/api/v1/feed-rule-policy',headers=auth(READ)).json()=={'mode':'review','revision':0}
    finally:engine.dispose()

def test_direct_races_noop_restore_and_invalid_backup(tmp_path,monkeypatch):
    db,engine,ordinary,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";url=path+'/rule-requests';ctx=agent.get(path+'/configuration',headers=auth(READ)).json()
        assert ordinary.put('/api/v1/agent-feed-rules/settings',json={'mode':'direct','expected_revision':0}).json()['revision']==1
        data=proposal(ctx)
        with ThreadPoolExecutor(max_workers=2) as pool: replies=list(pool.map(lambda _:agent.post(url,headers=auth(RULES),json=data),range(2)))
        assert all(r.status_code==200 for r in replies) and replies[0].json()==replies[1].json()
        assert replies[0].json()['status']=='accepted' and replies[0].json()['result_revision']==1
        ctx=agent.get(path+'/configuration',headers=auth(READ)).json();same=proposal(ctx)
        assert agent.post(url,headers=auth(RULES),json=same).json()['result_revision']==1
        assert agent.post(url,headers=auth(RULES),json={**same,'request_id':str(uuid4()),'terms':['x','X']}).status_code==422
        archive=tmp_path/'rules.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.post(url,headers=auth(RULES),json=data).json()==replies[0].json()
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
        with sqlite3.connect(db) as c:c.execute("UPDATE agent_feed_rule_requests SET terms_json='[\"x\", \"x\"]' WHERE id=?",(data['request_id'],))
        with pytest.raises(BackupError,match='pravidel výběru'):create_backup(tmp_path,tmp_path/'bad.zip')
    finally:engine.dispose()

def test_policy_rule_change_rollback_and_older_restore(tmp_path,monkeypatch):
    db,engine,ordinary,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";url=path+'/rule-requests';ctx=agent.get(path+'/configuration',headers=auth(READ)).json();data=proposal(ctx)
        assert agent.post(url,headers=auth(RULES),json=data).status_code==200
        with sqlite3.connect(db) as c:c.execute("CREATE TRIGGER fail_rule_accept BEFORE UPDATE OF status ON agent_feed_rule_requests BEGIN SELECT RAISE(ABORT,'failure'); END")
        unsafe=TestClient(ordinary.app,raise_server_exceptions=False);target='/api/v1/agent-feed-rules/requests/'+data['request_id']
        assert unsafe.post(target+'/accept').status_code==500
        assert ordinary.get(path+'/selection-rule').json()['revision']==0
        with sqlite3.connect(db) as c:c.execute('DROP TRIGGER fail_rule_accept')
        assert ordinary.put('/api/v1/agent-feed-rules/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        assert ordinary.post(target+'/accept').status_code==409
        assert ordinary.post(target+'/reject').json()['status']=='rejected'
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
            c.execute('DROP TABLE agent_feed_rule_requests');c.execute('DROP TABLE agent_feed_rule_policy')
            c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0066_agent_feed_updates'")
        engine.dispose();archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0066_agent_feed_updates')
        restore_backup(archive,tmp_path/'restored')
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as c:
            assert c.execute('SELECT count(*) FROM agent_feed_rule_requests').fetchone()[0]==0
    finally:engine.dispose()

def test_real_mcp_review_and_recover_interrupted_direct_request(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,ordinary,_,feed=setup(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_feed_rule
original=agent_feed_rule.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_feed_rule.submit=delayed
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
            'NEWSRS_AGENT_FEED_RULES_WRITE_TOKEN':RULES,'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS,FEED_RULES_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                assert (await mcp.call_tool('get_feed_rule_policy',{})).structured_content=={'revision':0,'mode':'review'}
                ctx=(await mcp.call_tool('get_feed_configuration',{'feed_id':feed['id']})).structured_content
                data=proposal(ctx);pending=asyncio.create_task(mcp.call_tool('request_feed_selection_rule',{'feed_id':feed['id'],'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Request did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_feed_rule_request',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['status']=='pending'
                assert ordinary.post('/api/v1/agent-feed-rules/requests/'+data['request_id']+'/accept').json()['result_revision']==1
                result=await mcp.call_tool('get_feed_rule_request',{'request_id':data['request_id']})
                assert result.structured_content['status']=='accepted'
                repeat=await mcp.call_tool('request_feed_selection_rule',{'feed_id':feed['id'],'request':data})
                assert not repeat.is_error and repeat.structured_content==result.structured_content
                assert (await mcp.call_tool('get_feed_selection_rule',{'feed_id':feed['id']})).structured_content['terms']==['energie']
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and RULES not in out+err

def test_reviewed_rule_only_selects_matching_new_rss_items(tmp_path,monkeypatch):
    from datetime import datetime, timezone
    from email.utils import format_datetime
    from newsrs.rss_fetch import FeedResponse
    _,engine,ordinary,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";before=ordinary.get('/api/v1/articles').json()
        ctx=agent.get(path+'/configuration',headers=auth(READ)).json();data=proposal(ctx)
        assert agent.post(path+'/rule-requests',headers=auth(RULES),json=data).status_code==200
        assert ordinary.post('/api/v1/agent-feed-rules/requests/'+data['request_id']+'/accept').status_code==200
        published=format_datetime(datetime.now(timezone.utc))
        body=f'''<rss><channel><item><guid>agent-rule-match</guid><title>Energie dnes</title><pubDate>{published}</pubDate></item><item><guid>agent-rule-miss</guid><title>Zprava o vode</title><pubDate>{published}</pubDate></item></channel></rss>'''.encode()
        monkeypatch.setattr('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,body,None,None,url))
        assert ordinary.post(path+'/refresh').status_code==200
        after=ordinary.get('/api/v1/articles').json()
        assert next(x for x in after if x['title']=='Energie dnes')['decision_origin']=='automatic'
        assert next(x for x in after if x['title']=='Zprava o vode')['decision'] is None
        assert {x['id']:x['decision'] for x in before}.items() <= {x['id']:x['decision'] for x in after}.items()
    finally:engine.dispose()
