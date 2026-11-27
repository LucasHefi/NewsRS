from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import datetime,timezone
from email.utils import format_datetime
import sqlite3
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from newsrs.backup_bundle import create_backup,restore_backup
from newsrs.rss_fetch import FeedResponse,FetchError
from test_agent_audio_api import client,auth
from test_job_queue import fixture_queue

READ='n'*43
REFRESH='F'*43
FEEDS='W'*43

def setup(tmp_path,monkeypatch):
    db,engine,_,_,ordinary,feed,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_FEED_REFRESH_TOKEN',REFRESH);monkeypatch.setenv('NEWSRS_AGENT_FEEDS_WRITE_TOKEN',FEEDS)
    return db,engine,ordinary,client(),feed

def make_request(ctx):return {'request_id':str(uuid4()),'expected_version':ctx['version'],'expected_rule_revision':ctx['rule_revision']}
def body():
    published=format_datetime(datetime.now(timezone.utc))
    return f'<rss><channel><item><guid>agent-fetch-new</guid><title>Energie nyní</title><pubDate>{published}</pubDate></item></channel></rss>'.encode()

def test_reviewed_refresh_once_and_backup(tmp_path,monkeypatch):
    _,engine,ui,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";ctx=agent.get(path+'/configuration',headers=auth(READ)).json();request=make_request(ctx)
        assert ui.put(path+'/selection-rule',json={'enabled':True,'terms':['energie'],'max_age_hours':24,'expected_revision':0}).status_code==200
        request['expected_rule_revision']=1;url=path+'/refresh-requests'
        assert agent.post(url,headers=auth(FEEDS),json=request).status_code==403
        assert agent.post(url,headers=auth(READ),json=request).status_code==403
        queued=agent.post(url,headers=auth(REFRESH),json=request);assert queued.status_code==200 and queued.json()['status']=='pending'
        assert queued.json()['snapshot']['rule_terms']==['energie']
        detail='/api/v1/agent-feed-refresh/requests/'+request['request_id']
        local=ui.get(detail);assert local.status_code==200 and local.json()==queued.json()
        assert local.headers['cache-control']=='private, no-store'
        assert ui.get('/api/v1/agent-feed-refresh/requests/'+str(uuid4())).status_code==404
        assert ui.get('/api/v1/agent-feed-refresh/requests/not-a-uuid').status_code==422
        execute='/api/v1/feed-refresh-requests/'+request['request_id']+'/execute';assert agent.post(execute,headers=auth(REFRESH)).status_code==409
        accept='/api/v1/agent-feed-refresh/requests/'+request['request_id']+'/accept';assert ui.post(accept).json()['status']=='approved'
        calls=[]
        def fetch(url,**kw):calls.append(url);return FeedResponse(200,body(),None,None,url)
        monkeypatch.setattr('newsrs.refresh.fetch_feed',fetch)
        done=agent.post(execute,headers=auth(REFRESH));assert done.status_code==200,done.text
        assert done.json()['status']=='completed' and done.json()['result']['added']==1 and done.json()['result']['auto_selected']==1
        assert ui.get(detail).json()==done.json()
        assert agent.post(execute,headers=auth(REFRESH)).json()==done.json() and len(calls)==1
        assert agent.post(url,headers=auth(REFRESH),json=request).json()==done.json()
        assert agent.get('/api/v1/feed-refresh-requests/'+request['request_id'],headers=auth(READ)).json()==done.json()
        selected=[x for x in ui.get('/api/v1/articles').json() if x['title']=='Energie nyní']
        assert len(selected)==1 and selected[0]['decision_origin']=='automatic'
        archive=tmp_path/'refresh.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'));assert agent.post(execute,headers=auth(REFRESH)).json()==done.json() and len(calls)==1
    finally:engine.dispose()

def test_rule_or_policy_changes_during_fetch_rollback(tmp_path,monkeypatch):
    _,engine,ui,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";ctx=agent.get(path+'/configuration',headers=auth(READ)).json();request=make_request(ctx)
        assert ui.put('/api/v1/agent-feed-refresh/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        assert agent.post(path+'/refresh-requests',headers=auth(REFRESH),json=request).json()['status']=='approved'
        def fetch(url,**kw):
            assert ui.put(path+'/selection-rule',json={'enabled':True,'terms':[],'max_age_hours':24,'expected_revision':0}).status_code==200
            return FeedResponse(200,body(),None,None,url)
        monkeypatch.setattr('newsrs.refresh.fetch_feed',fetch)
        result=agent.post('/api/v1/feed-refresh-requests/'+request['request_id']+'/execute',headers=auth(REFRESH)).json()
        assert result['status']=='failed' and result['error_code']=='changed'
        assert not any(x['title']=='Energie nyní' for x in ui.get('/api/v1/articles').json())
        current=agent.get(path+'/configuration',headers=auth(READ)).json();next_request=make_request(current)
        assert agent.post(path+'/refresh-requests',headers=auth(REFRESH),json=next_request).status_code==200
        def flip(url,**kw):
            assert ui.put('/api/v1/agent-feed-refresh/settings',json={'mode':'review','expected_revision':1}).status_code==200
            return FeedResponse(200,body(),None,None,url)
        monkeypatch.setattr('newsrs.refresh.fetch_feed',flip)
        result=agent.post('/api/v1/feed-refresh-requests/'+next_request['request_id']+'/execute',headers=auth(REFRESH)).json()
        assert result['status']=='failed' and result['error_code']=='changed'
        assert not any(x['title']=='Energie nyní' for x in ui.get('/api/v1/articles').json())
    finally:engine.dispose()

def test_uncertain_failure_atomic_and_no_retry(tmp_path,monkeypatch):
    db,engine,ui,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";ctx=agent.get(path+'/configuration',headers=auth(READ)).json();request=make_request(ctx)
        ui.put('/api/v1/agent-feed-refresh/settings',json={'mode':'direct','expected_revision':0});agent.post(path+'/refresh-requests',headers=auth(REFRESH),json=request)
        calls=[]
        def fetch(url,**kw):calls.append(url);return FeedResponse(200,body(),None,None,url)
        monkeypatch.setattr('newsrs.refresh.fetch_feed',fetch)
        with sqlite3.connect(db) as c:c.execute("CREATE TRIGGER fail_finish BEFORE UPDATE OF status ON agent_feed_refresh_requests WHEN NEW.status='completed' BEGIN SELECT RAISE(ABORT,'failure'); END")
        endpoint='/api/v1/feed-refresh-requests/'+request['request_id']+'/execute'
        result=agent.post(endpoint,headers=auth(REFRESH));assert result.json()['status']=='uncertain'
        assert not any(x['title']=='Energie nyní' for x in ui.get('/api/v1/articles').json())
        assert agent.post(endpoint,headers=auth(REFRESH)).json()['status']=='uncertain' and len(calls)==1
    finally:engine.dispose()

def test_competing_execute_one_network_request(tmp_path,monkeypatch):
    _,engine,ui,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";ctx=agent.get(path+'/configuration',headers=auth(READ)).json();request=make_request(ctx)
        ui.put('/api/v1/agent-feed-refresh/settings',json={'mode':'direct','expected_revision':0});agent.post(path+'/refresh-requests',headers=auth(REFRESH),json=request)
        started=Event();release=Event();calls=[]
        def fetch(url,**kw):calls.append(url);started.set();assert release.wait(5);return FeedResponse(200,body(),None,None,url)
        monkeypatch.setattr('newsrs.refresh.fetch_feed',fetch);endpoint='/api/v1/feed-refresh-requests/'+request['request_id']+'/execute'
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(agent.post,endpoint,headers=auth(REFRESH));assert started.wait(5)
            second=pool.submit(agent.post,endpoint,headers=auth(REFRESH));assert second.result().json()['status']=='running'
            release.set();assert first.result().json()['status']=='completed'
        assert len(calls)==1
    finally:engine.dispose()

def test_old_0069_backup_restores_refresh_schema(tmp_path,monkeypatch):
    db,engine,_,_,_=setup(tmp_path,monkeypatch);engine.dispose()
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
        c.execute('DROP TABLE agent_feed_refresh_requests');c.execute('DROP TABLE agent_feed_refresh_policy')
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0069_gpu_metrics'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0069_gpu_metrics');restore_backup(archive,tmp_path/'restored')
    with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as c:assert c.execute('SELECT count(*) FROM agent_feed_refresh_requests').fetchone()[0]==0

def test_change_before_fetch_never_contacts_new_address(tmp_path,monkeypatch):
    import newsrs.agent_feed_refresh as workflow
    _,engine,ui,agent,_=setup(tmp_path,monkeypatch)
    try:
        fresh=ui.post('/api/v1/feeds',json={'title':'Prázdný zdroj','url':'https://example.org/approved'}).json();path='/api/v1/feeds/'+fresh['id']
        ctx=agent.get(path+'/configuration',headers=auth(READ)).json();request=make_request(ctx)
        ui.put('/api/v1/agent-feed-refresh/settings',json={'mode':'direct','expected_revision':0})
        assert agent.post(path+'/refresh-requests',headers=auth(REFRESH),json=request).status_code==200
        calls=[];monkeypatch.setattr('newsrs.refresh.fetch_feed',lambda url,**kw:calls.append(url))
        original=workflow.refresh_feed_with_lease
        def changed(*args,**kwargs):
            assert ui.patch(path,json={'url':'https://example.org/new-address'}).status_code==200
            return original(*args,**kwargs)
        monkeypatch.setattr(workflow,'refresh_feed_with_lease',changed)
        result=agent.post('/api/v1/feed-refresh-requests/'+request['request_id']+'/execute',headers=auth(REFRESH)).json()
        assert result['status']=='failed' and result['error_code']=='changed' and calls==[]
    finally:engine.dispose()

def test_real_mcp_interrupted_response_does_not_repeat_fetch(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,ui,_,feed=setup(tmp_path,monkeypatch)
    assert ui.put('/api/v1/agent-feed-refresh/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];done=tmp_path/'done';calls=tmp_path/'calls'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_feed_refresh,refresh
from newsrs.rss_fetch import FeedResponse
def fake(url,**kwargs):
 p=Path(os.environ['NEWSRS_TEST_CALLS']);p.write_text(p.read_text()+'x' if p.exists() else 'x')
 return FeedResponse(200,b'<rss><channel><item><guid>agent-test</guid><title>Synteticka zprava</title></item></channel></rss>',None,None,url)
refresh.fetch_feed=fake
original=agent_feed_refresh.execute
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_DONE']).write_text('done')
 time.sleep(2)
 return result
agent_feed_refresh.execute=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_DONE=str(done),NEWSRS_TEST_CALLS=str(calls))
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
            'NEWSRS_AGENT_FEED_REFRESH_TOKEN':REFRESH,'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS,FEED_REFRESH'})
        async def exercise():
            async with Client(params) as mcp:
                ctx=(await mcp.call_tool('get_feed_configuration',{'feed_id':feed['id']})).structured_content;data=make_request(ctx)
                proposed=await mcp.call_tool('request_feed_refresh',{'feed_id':feed['id'],'request':data})
                assert not proposed.is_error and proposed.structured_content['status']=='approved'
                pending=asyncio.create_task(mcp.call_tool('execute_feed_refresh',{'request_id':data['request_id']}))
                for _ in range(100):
                    if done.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Refresh did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_feed_refresh_request',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['status']=='completed' and result.structured_content['result']['added']==1
                again=await mcp.call_tool('execute_feed_refresh',{'request_id':data['request_id']})
                assert not again.is_error and again.structured_content==result.structured_content
                assert calls.read_text()=='x'
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and REFRESH not in out+err

def test_fetch_failure_is_terminal_and_expiry_is_recoverable(tmp_path,monkeypatch):
    from datetime import timedelta
    from newsrs.alert_history import timestamp
    _,engine,ui,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";ctx=agent.get(path+'/configuration',headers=auth(READ)).json();request=make_request(ctx)
        ui.put('/api/v1/agent-feed-refresh/settings',json={'mode':'direct','expected_revision':0});agent.post(path+'/refresh-requests',headers=auth(REFRESH),json=request)
        calls=[]
        def fail(url,**kw):calls.append(url);raise FetchError('testovací síťová chyba')
        monkeypatch.setattr('newsrs.refresh.fetch_feed',fail)
        endpoint='/api/v1/feed-refresh-requests/'+request['request_id']+'/execute'
        result=agent.post(endpoint,headers=auth(REFRESH));assert result.json()['status']=='failed' and result.json()['error_code']=='fetch_failed'
        assert agent.post(endpoint,headers=auth(REFRESH)).json()==result.json() and len(calls)==1
        ctx=agent.get(path+'/configuration',headers=auth(READ)).json();other=make_request(ctx)
        agent.post(path+'/refresh-requests',headers=auth(REFRESH),json=other)
        started=timestamp((datetime.now(timezone.utc)-timedelta(seconds=130)).isoformat())
        db=tmp_path/'newsrs.sqlite3'
        with sqlite3.connect(db) as c:c.execute("UPDATE agent_feed_refresh_requests SET status='running',started_at=? WHERE id=?",(started,other['request_id']))
        expired=agent.get('/api/v1/feed-refresh-requests/'+other['request_id'],headers=auth(READ)).json()
        assert expired['status']=='uncertain' and agent.post('/api/v1/feed-refresh-requests/'+other['request_id']+'/execute',headers=auth(REFRESH)).json()['status']=='uncertain'
    finally:engine.dispose()

def test_restore_invalidates_approvals_and_interrupted_fetch(tmp_path,monkeypatch):
    _,engine,ui,agent,feed=setup(tmp_path,monkeypatch)
    try:
        path=f"/api/v1/feeds/{feed['id']}";ctx=agent.get(path+'/configuration',headers=auth(READ)).json()
        pending=make_request(ctx);approved=make_request(ctx);running=make_request(ctx)
        for request in (pending,approved,running):assert agent.post(path+'/refresh-requests',headers=auth(REFRESH),json=request).status_code==200
        for request in (approved,running):assert ui.post('/api/v1/agent-feed-refresh/requests/'+request['request_id']+'/accept').json()['status']=='approved'
        started=Event();release=Event();calls=[]
        def fetch(url,**kw):calls.append(url);started.set();assert release.wait(15);return FeedResponse(200,body(),None,None,url)
        monkeypatch.setattr('newsrs.refresh.fetch_feed',fetch)
        endpoint='/api/v1/feed-refresh-requests/'+running['request_id']+'/execute'
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(agent.post,endpoint,headers=auth(REFRESH));assert started.wait(5)
            archive=tmp_path/'running.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
            release.set();assert future.result().json()['status']=='completed'
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        for request,status in ((pending,'expired'),(approved,'expired'),(running,'uncertain')):
            result=agent.get('/api/v1/feed-refresh-requests/'+request['request_id'],headers=auth(READ)).json()
            assert result['status']==status
        assert agent.post('/api/v1/feed-refresh-requests/'+approved['request_id']+'/execute',headers=auth(REFRESH)).status_code==409
        assert agent.post(endpoint,headers=auth(REFRESH)).json()['status']=='uncertain' and len(calls)==1
    finally:engine.dispose()
