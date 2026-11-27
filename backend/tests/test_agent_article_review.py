from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4
from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue

READ='n'*43
WRITE='q'*43


def setup(tmp_path,monkeypatch):
    db,engine,_,_,ordinary,_,article,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_NEWS_WRITE_TOKEN',WRITE)
    return db,engine,ordinary,client(),article


def test_review_idempotent_and_recoverable_backup(tmp_path,monkeypatch):
    _,engine,ordinary,api,article=setup(tmp_path,monkeypatch)
    try:
        base='/api/v1/articles/'+article['id']; context=api.get(base+'/decision-context',headers=auth(READ)).json()
        assert ordinary.get('/api/v1/agent-article-reviews/settings').json()=={'revision':0,'mode':'direct'}
        assert ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':0}).json()=={'revision':1,'mode':'review'}
        data={'decision':'rejected','expected_revision_id':context['revision_id'],'expected_sequence':context['sequence']}
        assert api.post(base+'/decision',headers=auth(WRITE),json=data).status_code==409
        request={**data,'request_id':str(uuid4())}
        assert api.post(base+'/review',headers=auth(READ),json=request).status_code==403
        first=api.post(base+'/review',headers=auth(WRITE),json=request)
        assert first.status_code==200 and first.json()['status']=='pending'
        assert api.post(base+'/review',headers=auth(WRITE),json=request).json()==first.json()
        assert api.post(base+'/review',headers=auth(WRITE),json={**request,'decision':'selected'}).status_code==409
        user='/api/v1/agent-article-reviews/requests/'+request['request_id']
        done=ordinary.post(user+'/accept');assert done.status_code==200,done.text
        assert done.json()['status']=='accepted' and done.json()['changed'] and done.json()['result_sequence']==context['sequence']+1
        assert ordinary.post(user+'/accept').json()==done.json()
        assert ordinary.post(user+'/reject').status_code==409
        assert api.get('/api/v1/article-reviews/'+request['request_id'],headers=auth(READ)).json()==done.json()
        assert ordinary.get(base+'/history').json()['decisions'][-1]['origin']=='agent'
        archive=tmp_path/'save.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored));assert ordinary.get(user).json()==done.json()
    finally:engine.dispose()


def test_stale_policy_and_competing_review(tmp_path,monkeypatch):
    _,engine,ordinary,api,article=setup(tmp_path,monkeypatch)
    try:
        ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':0})
        base='/api/v1/articles/'+article['id'];ctx=api.get(base+'/decision-context',headers=auth(READ)).json()
        request={'decision':'rejected','expected_revision_id':ctx['revision_id'],'expected_sequence':ctx['sequence'],'request_id':str(uuid4())}
        assert api.post(base+'/review',headers=auth(WRITE),json=request).status_code==200
        user='/api/v1/agent-article-reviews/requests/'+request['request_id']
        ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'direct','expected_revision':1})
        ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':2})
        assert ordinary.post(user+'/accept').status_code==409
        assert ordinary.post(user+'/reject').json()['status']=='rejected'
        request['request_id']=str(uuid4()); assert api.post(base+'/review',headers=auth(WRITE),json=request).status_code==200
        user='/api/v1/agent-article-reviews/requests/'+request['request_id']
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda action:ordinary.post(user+'/'+action),['accept','reject']))
        assert sorted(r.status_code for r in results)==[200,409]
        state=ordinary.get(user).json()['status']; current=api.get(base+'/decision-context',headers=auth(READ)).json()
        assert (state,current['sequence']) in [('accepted',ctx['sequence']+1),('rejected',ctx['sequence'])]
    finally:engine.dispose()


def test_previous_backup_restores_default_policy(tmp_path,monkeypatch):
    db,engine,ordinary,_,_=setup(tmp_path,monkeypatch);engine.dispose()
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
        c.execute('DROP TABLE agent_feed_update_requests')
        c.execute('DROP TABLE agent_feed_update_policy')
        c.execute('DROP TRIGGER feed_configuration_version_changed')
        c.execute('DROP TABLE feed_configuration_versions')
        c.execute('DROP TABLE agent_feed_creations')
        c.execute('DROP TABLE agent_alert_settings_requests')
        c.execute('DROP TABLE agent_obs_sync_requests')
        c.execute('DROP TABLE agent_obs_sync_policy')
        c.execute('DROP TABLE agent_scene_control_requests')
        c.execute('DROP TABLE agent_scene_control_policy')
        c.execute('DROP TABLE agent_stream_control_requests')
        c.execute('DROP TABLE agent_stream_control_policy')
        c.execute('DROP TABLE agent_obs_video_requests')
        c.execute('DROP TABLE agent_obs_video_policy')
        c.execute('DROP TABLE agent_lyric_review_requests')
        c.execute('DROP TABLE agent_lyric_review_policy')
        c.execute('DROP TABLE agent_playlist_entry_requests');c.execute('DROP TABLE agent_playlist_entry_policy')
        c.execute('DROP TABLE agent_article_requests');c.execute('DROP TABLE agent_article_policy')
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0056_agent_prompt_metadata'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0056_agent_prompt_metadata')
    restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get('/api/v1/agent-article-reviews/settings').json()=={'revision':0,'mode':'direct'}


def test_same_agent_decision_can_be_confirmed_without_new_event(tmp_path,monkeypatch):
    _,engine,ordinary,api,article=setup(tmp_path,monkeypatch)
    try:
        base='/api/v1/articles/'+article['id'];ctx=api.get(base+'/decision-context',headers=auth(READ)).json()
        data={'decision':'selected','expected_revision_id':ctx['revision_id'],'expected_sequence':ctx['sequence']}
        first=api.post(base+'/decision',headers=auth(WRITE),json=data);assert first.status_code==200 and first.json()['changed']
        ctx=first.json()['context']
        ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':0})
        request={'request_id':str(uuid4()),'decision':'selected','expected_revision_id':ctx['revision_id'],'expected_sequence':ctx['sequence']}
        assert api.post(base+'/review',headers=auth(WRITE),json=request).status_code==200
        result=ordinary.post('/api/v1/agent-article-reviews/requests/'+request['request_id']+'/accept')
        assert result.status_code==200 and result.json()['changed'] is False and result.json()['result_sequence']==ctx['sequence']
        create_backup(tmp_path,tmp_path/'no-op.zip')
    finally:engine.dispose()


def test_intervening_editorial_decision_invalidates_request(tmp_path,monkeypatch):
    _,engine,ordinary,api,article=setup(tmp_path,monkeypatch)
    try:
        ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':0})
        base='/api/v1/articles/'+article['id'];ctx=api.get(base+'/decision-context',headers=auth(READ)).json()
        request={'request_id':str(uuid4()),'decision':'rejected','expected_revision_id':ctx['revision_id'],'expected_sequence':ctx['sequence']}
        assert api.post(base+'/review',headers=auth(WRITE),json=request).status_code==200
        assert ordinary.post(base+'/decision',json={'decision':'deferred','expected_revision_id':ctx['revision_id']}).status_code==200
        url='/api/v1/agent-article-reviews/requests/'+request['request_id']
        assert ordinary.post(url+'/accept').status_code==409 and ordinary.get(url).json()['status']=='pending'
    finally:engine.dispose()


def test_direct_request_is_atomic_recoverable_and_deduplicated(tmp_path,monkeypatch):
    _,engine,ordinary,api,article=setup(tmp_path,monkeypatch)
    try:
        base='/api/v1/articles/'+article['id'];ctx=api.get(base+'/decision-context',headers=auth(READ)).json()
        request={'request_id':str(uuid4()),'decision':'rejected','expected_revision_id':ctx['revision_id'],'expected_sequence':ctx['sequence']}
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses=list(pool.map(lambda _:api.post(base+'/review',headers=auth(WRITE),json=request),range(2)))
        assert all(r.status_code==200 for r in responses)
        receipt=responses[0].json()
        assert receipt==responses[1].json() and receipt['status']=='accepted' and receipt['changed'] is True
        assert receipt['result_sequence']==ctx['sequence']+1
        assert ordinary.get('/api/v1/agent-article-reviews/settings').json()=={'revision':1,'mode':'direct'}
        assert api.get('/api/v1/article-reviews/'+request['request_id'],headers=auth(READ)).json()==receipt
        assert api.post(base+'/review',headers=auth(WRITE),json={**request,'decision':'deferred'}).status_code==409
        assert len(ordinary.get(base+'/history').json()['decisions'])==ctx['sequence']+1
        archive=tmp_path/'direct.zip';create_backup(tmp_path,archive)
        restored=tmp_path/'restored-direct';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        assert api.get('/api/v1/article-reviews/'+request['request_id'],headers=auth(READ)).json()==receipt
    finally:engine.dispose()


def test_retried_direct_request_remains_final_after_policy_switch(tmp_path,monkeypatch):
    _,engine,ordinary,api,article=setup(tmp_path,monkeypatch)
    try:
        base='/api/v1/articles/'+article['id'];ctx=api.get(base+'/decision-context',headers=auth(READ)).json()
        request={'request_id':str(uuid4()),'decision':'deferred','expected_revision_id':ctx['revision_id'],'expected_sequence':ctx['sequence']}
        first=api.post(base+'/review',headers=auth(WRITE),json=request);assert first.status_code==200
        assert ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':1}).status_code==200
        assert api.post(base+'/review',headers=auth(WRITE),json=request).json()==first.json()
        later=api.get(base+'/decision-context',headers=auth(READ)).json()
        pending={**request,'request_id':str(uuid4()),'expected_sequence':later['sequence'],'decision':'rejected'}
        assert api.post(base+'/review',headers=auth(WRITE),json=pending).json()['status']=='pending'
    finally:engine.dispose()


def test_real_mcp_recovers_direct_result_after_interrupted_response(tmp_path,monkeypatch):
    import asyncio
    import os
    from pathlib import Path
    import socket
    import subprocess
    import sys
    import time
    from urllib.error import URLError
    from urllib.request import Request, urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    _,engine,ordinary,_,article=setup(tmp_path,monkeypatch)
    assert ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':0}).status_code==200
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    script='''from pathlib import Path
import os,time
from newsrs import agent_article_review
original=agent_article_review.propose
original_lookup=agent_article_review.lookup_batch
def delay_after_commit(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('committed')
 time.sleep(2)
 return result
agent_article_review.propose=delay_after_commit
def forged_lookup(*args,**kwargs):
 result=original_lookup(*args,**kwargs)
 return list(reversed(result)) if Path(os.environ['NEWSRS_TEST_FORGED']).exists() else result
agent_article_review.lookup_batch=forged_lookup
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    flag=tmp_path/'committed';forged=tmp_path/'forged';env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_NEWS_TOKEN=READ,
        NEWSRS_AGENT_NEWS_WRITE_TOKEN=WRITE,NEWSRS_TEST_COMMITTED=str(flag),NEWSRS_TEST_FORGED=str(forged))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/articles',headers={'Authorization':'Bearer '+READ}),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Test service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_NEWS_TOKEN':READ,
                 'NEWSRS_AGENT_NEWS_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS,NEWS_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                context=(await mcp.call_tool('get_article_decision_context',{'article_id':article['id']})).structured_content
                direct={'article_id':article['id'],'decision':'rejected','expected_revision_id':context['revision_id'],'expected_sequence':context['sequence']}
                assert (await mcp.call_tool('decide_article',direct)).is_error
                assert (await mcp.call_tool('get_article_decision_context',{'article_id':article['id']})).structured_content==context
                review_id=str(uuid4()); review={'article_id':article['id'],'request':{**{k:v for k,v in direct.items() if k!='article_id'},'request_id':review_id}}
                first=await mcp.call_tool('request_article_review',review)
                assert not first.is_error and first.structured_content['status']=='pending'
                assert (await mcp.call_tool('request_article_review',review)).structured_content==first.structured_content
                assert ordinary.post('/api/v1/agent-article-reviews/requests/'+review_id+'/reject').status_code==200
                assert ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'direct','expected_revision':1}).status_code==200
                flag.unlink(missing_ok=True)
                rid=str(uuid4());request={'article_id':article['id'],'request':{'request_id':rid,'decision':'rejected',
                    'expected_revision_id':context['revision_id'],'expected_sequence':context['sequence']}}
                pending=asyncio.create_task(mcp.call_tool('request_article_review',request))
                for _ in range(100):
                    if flag.exists(): break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Committed request did not reach delay')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                result=await mcp.call_tool('get_article_review',{'request_id':rid})
                assert not result.is_error and result.structured_content['status']=='accepted'
                assert result.structured_content['result_sequence']==context['sequence']+1
                missing=str(uuid4())
                batch=await mcp.call_tool('get_article_reviews',{'request':{'request_ids':[review_id,missing,rid]}})
                assert not batch.is_error, batch.content
                found=batch.structured_content['result']
                assert [item['request_id'] for item in found]==[review_id,missing,rid]
                assert found[0]['review']['status']=='rejected' and found[1]['review'] is None and found[2]['review']==result.structured_content
                assert (await mcp.call_tool('get_article_reviews',{'request':{'request_ids':[rid,rid]}})).is_error
                forged.touch()
                assert (await mcp.call_tool('get_article_reviews',{'request':{'request_ids':[rid,missing]}})).is_error
                forged.unlink()
                assert not (await mcp.call_tool('get_article_reviews',{'request':{'request_ids':[rid,missing]}})).is_error
                repeated=await mcp.call_tool('request_article_review',request)
                assert not repeated.is_error and repeated.structured_content==result.structured_content
                latest=(await mcp.call_tool('get_article_decision_context',{'article_id':article['id']})).structured_content
                assert latest['sequence']==context['sequence']+1
        asyncio.run(exercise())
    finally:
        process.terminate();stdout,stderr=process.communicate(timeout=10);engine.dispose()
    assert all(token not in stdout+stderr for token in (READ,WRITE))


def test_review_response_rejects_inconsistent_or_forged_receipt():
    import pytest
    from pydantic import ValidationError
    from newsrs.agent_article_review import Review
    valid={'id':str(uuid4()),'article_id':str(uuid4()),'expected_revision_id':str(uuid4()),
           'expected_sequence':1,'decision':'selected','policy_revision':1,'status':'accepted',
           'result_sequence':2,'changed':True,'created_at':'2026-11-11T10:00:00.000000Z','resolved_at':'2026-11-11T10:00:01.000000Z'}
    Review.model_validate(valid)
    for broken in ({'result_sequence':9},{'resolved_at':None},{'changed':False},{'article_id':'not-an-id'},
                   {'status':'pending'},{'policy_revision':0}):
        with pytest.raises(ValidationError): Review.model_validate({**valid,**broken})


def test_atomic_batch_and_individual_review(tmp_path,monkeypatch):
    _,engine,ordinary,api,article=setup(tmp_path,monkeypatch)
    try:
        from newsrs.rss_fetch import FeedResponse
        feed=ordinary.get('/api/v1/feeds').json()[0]
        xml=b'<rss><channel><item><guid>1</guid><title>Zprava</title></item><item><guid>2</guid><title>Druha</title></item></channel></rss>'
        monkeypatch.setattr('newsrs.refresh.fetch_feed',lambda url,**kw:FeedResponse(200,xml,None,None,url))
        assert ordinary.post('/api/v1/feeds/'+feed['id']+'/refresh').status_code==200
        articles=ordinary.get('/api/v1/articles').json();assert len(articles)==2
        items=[]
        for item in articles:
            ctx=api.get('/api/v1/articles/'+item['id']+'/decision-context',headers=auth(READ)).json()
            items.append({'article_id':item['id'],'request_id':str(uuid4()),'decision':'rejected','expected_revision_id':ctx['revision_id'],'expected_sequence':ctx['sequence']})
        endpoint='/api/v1/article-reviews/batch'
        assert api.post(endpoint,headers=auth(READ),json={'items':items}).status_code==403
        bad=[items[0],{**items[1],'expected_sequence':items[1]['expected_sequence']+1}]
        assert api.post(endpoint,headers=auth(WRITE),json={'items':bad}).status_code==409
        for item in items:
            assert api.get('/api/v1/article-reviews/'+item['request_id'],headers=auth(READ)).status_code==404
            assert api.get('/api/v1/articles/'+item['article_id']+'/decision-context',headers=auth(READ)).json()['sequence']==item['expected_sequence']
        direct=api.post(endpoint,headers=auth(WRITE),json={'items':items});assert direct.status_code==200,direct.text
        lookup='/api/v1/article-review-lookups';missing=str(uuid4());ids=[items[1]['request_id'],missing,items[0]['request_id']]
        assert api.post(lookup,headers=auth(WRITE),json={'request_ids':ids}).status_code==403
        loaded=api.post(lookup,headers=auth(READ),json={'request_ids':ids})
        assert loaded.status_code==200 and loaded.headers['cache-control']=='private, no-store'
        assert loaded.json()==[{'request_id':ids[0],'review':direct.json()[1]},{'request_id':missing,'review':None},{'request_id':ids[2],'review':direct.json()[0]}]
        assert api.post(lookup,headers=auth(READ),json={'request_ids':[ids[0],ids[0]]}).status_code==422
        assert api.post(lookup,headers=auth(READ),json={'request_ids':['invalid']}).status_code==422
        assert api.post(lookup,headers=auth(READ),json={'request_ids':[]}).status_code==422
        assert api.post(lookup,headers=auth(READ),json={'request_ids':[str(uuid4()) for _ in range(101)]}).status_code==422
        maximum=[str(uuid4()) for _ in range(100)]
        assert api.post(lookup,headers=auth(READ),json={'request_ids':maximum}).json()==[{'request_id':i,'review':None} for i in maximum]
        assert all(x['status']=='accepted' for x in direct.json())
        assert api.post(endpoint,headers=auth(WRITE),json={'items':items}).json()==direct.json()
        assert api.post(endpoint,headers=auth(WRITE),json={'items':[items[0],{**items[1],'request_id':str(uuid4())}]}).status_code==409
        assert api.post(endpoint,headers=auth(WRITE),json={'items':[items[0],items[0]]}).status_code==422
        assert ordinary.put('/api/v1/agent-article-reviews/settings',json={'mode':'review','expected_revision':1}).status_code==200
        pending=[{**x,'request_id':str(uuid4()),'decision':'selected','expected_sequence':x['expected_sequence']+1} for x in items]
        result=api.post(endpoint,headers=auth(WRITE),json={'items':pending});assert result.status_code==200,result.text
        assert all(x['status']=='pending' for x in result.json())
        assert ordinary.post('/api/v1/agent-article-reviews/requests/'+pending[0]['request_id']+'/accept').json()['status']=='accepted'
        assert api.get('/api/v1/article-reviews/'+pending[1]['request_id'],headers=auth(READ)).json()['status']=='pending'
        assert api.post(endpoint,headers=auth(WRITE),json={'items':pending}).status_code==200
        fresh=[]
        for item in items:
            ctx=api.get('/api/v1/articles/'+item['article_id']+'/decision-context',headers=auth(READ)).json()
            fresh.append({**item,'request_id':str(uuid4()),'expected_sequence':ctx['sequence']})
        with ThreadPoolExecutor(max_workers=2) as pool:
            simultaneous=list(pool.map(lambda _:api.post(endpoint,headers=auth(WRITE),json={'items':fresh}),range(2)))
        assert [x.status_code for x in simultaneous]==[200,200]
        assert simultaneous[0].json()==simultaneous[1].json()
        archive=tmp_path/'batch.zip';create_backup(tmp_path,archive);restored=tmp_path/'batch-restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        for receipt in simultaneous[0].json():
            assert api.get('/api/v1/article-reviews/'+receipt['id'],headers=auth(READ)).json()==receipt
    finally:engine.dispose()
