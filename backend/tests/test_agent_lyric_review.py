from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue

READ = 'g' * 43
WRITE = 'G' * 43

def setup(tmp_path, monkeypatch):
    db, engine, _, _, ordinary, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_REVIEW_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_APPROVE_TOKEN', WRITE)
    lyric = ordinary.post('/api/v1/lyrics', json={'article_id': article['id'], 'article_revision_id': article['current_revision_id'], 'title': 'Návrh', 'body': 'Zkušební text'}).json()
    return db, engine, ordinary, client(), article, lyric

def test_review_idempotency_permissions_and_backup(tmp_path, monkeypatch):
    _, engine, ordinary, api, _, lyric = setup(tmp_path, monkeypatch)
    try:
        base='/api/v1/lyrics/'+lyric['id']; request={'request_id':str(uuid4()), 'expected_revision_id':lyric['current']['id']}
        assert api.get('/api/v1/lyric-reviews/policy', headers=auth(READ)).json()=={'mode':'review','revision':0}
        assert api.post(base+'/review',headers=auth(READ),json=request).status_code==403
        assert api.get('/api/v1/lyric-reviews/policy',headers=auth(WRITE)).status_code==403
        pending=api.post(base+'/review',headers=auth(WRITE),json=request)
        assert pending.status_code==200 and pending.json()['status']=='pending'
        assert api.post(base+'/review',headers=auth(WRITE),json=request).json()==pending.json()
        assert api.post(base+'/review',headers=auth(WRITE),json={**request,'expected_revision_id':str(uuid4())}).status_code==409
        user='/api/v1/agent-lyric-reviews/requests/'+request['request_id']
        done=ordinary.post(user+'/accept'); assert done.status_code==200, done.text
        assert done.json()['changed'] and done.json()['status']=='accepted'
        assert ordinary.post(user+'/accept').json()==done.json()
        assert ordinary.post(user+'/reject').status_code==409
        assert api.get('/api/v1/lyric-reviews/'+request['request_id'],headers=auth(READ)).json()==done.json()
        approved=ordinary.get(base).json()['current']
        assert approved['status']=='approved' and approved['editor']=='agent'
        archive=tmp_path/'save.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored));assert ordinary.get(user).json()==done.json()
    finally: engine.dispose()

def test_policy_sources_versions_and_competing_decisions(tmp_path,monkeypatch):
    _,engine,ordinary,api,article,lyric=setup(tmp_path,monkeypatch)
    try:
        base='/api/v1/lyrics/'+lyric['id']; user='/api/v1/agent-lyric-reviews'; data={'request_id':str(uuid4()),'expected_revision_id':lyric['current']['id']}
        assert api.post(base+'/review',headers=auth(WRITE),json=data).status_code==200
        assert ordinary.put(user+'/settings',json={'mode':'direct','expected_revision':1}).status_code==200
        assert ordinary.put(user+'/settings',json={'mode':'review','expected_revision':2}).status_code==200
        assert ordinary.post(user+'/requests/'+data['request_id']+'/accept').status_code==409
        assert ordinary.post(user+'/requests/'+data['request_id']+'/reject').status_code==200
        data['request_id']=str(uuid4()); assert api.post(base+'/review',headers=auth(WRITE),json=data).status_code==200
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda action:ordinary.post(user+'/requests/'+data['request_id']+'/'+action),['accept','reject']))
        assert sorted(x.status_code for x in results)==[200,409]
        current=ordinary.get(base).json()['current']; data={'request_id':str(uuid4()),'expected_revision_id':current['id']}
        assert api.post(base+'/review',headers=auth(WRITE),json=data).status_code==200
        assert ordinary.post(f"/api/v1/articles/{article['id']}/decision",json={'decision':'rejected'}).status_code==200
        assert ordinary.post(user+'/requests/'+data['request_id']+'/accept').status_code==409
        assert ordinary.post(user+'/requests/'+data['request_id']+'/reject').status_code==200
    finally: engine.dispose()

def test_direct_atomic_replay_noop_and_stale_revision(tmp_path,monkeypatch):
    _,engine,ordinary,api,_,lyric=setup(tmp_path,monkeypatch)
    try:
        base='/api/v1/lyrics/'+lyric['id']; settings='/api/v1/agent-lyric-reviews/settings'
        assert ordinary.put(settings,json={'mode':'direct','expected_revision':0}).json()=={'mode':'direct','revision':1}
        data={'request_id':str(uuid4()),'expected_revision_id':lyric['current']['id']}
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda _:api.post(base+'/review',headers=auth(WRITE),json=data),range(2)))
        assert all(x.status_code==200 for x in results) and results[0].json()==results[1].json()
        assert results[0].json()['status']=='accepted' and results[0].json()['changed']
        assert api.post(base+'/review',headers=auth(WRITE),json={**data,'request_id':str(uuid4())}).status_code==409
        current=ordinary.get(base).json()['current']; noop=api.post(base+'/review',headers=auth(WRITE),json={'request_id':str(uuid4()),'expected_revision_id':current['id']})
        assert noop.status_code==200 and noop.json()['changed'] is False
        create_backup(tmp_path,tmp_path/'noop.zip')
    finally:engine.dispose()

def test_previous_schema_restored(tmp_path,monkeypatch):
    db,engine,ordinary,_,_,_=setup(tmp_path,monkeypatch);engine.dispose()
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
        c.execute('DROP TABLE agent_lyric_review_requests');c.execute('DROP TABLE agent_lyric_review_policy')
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0058_agent_playlist_changes'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0058_agent_playlist_changes')
    restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get('/api/v1/agent-lyric-reviews/settings').json()=={'revision':0,'mode':'review'}

def test_real_stdio_mcp_review_and_recovery(tmp_path,monkeypatch):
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
    _,engine,ordinary,_,_,lyric=setup(tmp_path,monkeypatch)
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1',0)); port=reservation.getsockname()[1]
    backend=Path(__file__).resolve().parents[1]
    env=os.environ.copy(); env.update(NEWSRS_AGENT_LYRICS_REVIEW_TOKEN=READ,NEWSRS_AGENT_LYRICS_APPROVE_TOKEN=WRITE)
    process=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/lyric-reviews/policy',headers={'Authorization':'Bearer '+READ}),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Test service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'NEWSRS_AGENT_AUDIO_PORT':str(port),'PYTHONPATH':str(backend),'NEWSRS_AGENT_LYRICS_REVIEW_TOKEN':READ,
            'NEWSRS_AGENT_LYRICS_APPROVE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'LYRICS_REVIEW,LYRICS_APPROVE'})
        async def exercise():
            async with Client(params) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools}=={'get_lyric_review_policy','get_lyric_review','request_lyric_approval'}
                assert (await mcp.call_tool('get_lyric_review_policy',{})).structured_content['mode']=='review'
                rid=str(uuid4()); data={'document_id':lyric['id'],'request':{'request_id':rid,'expected_revision_id':lyric['current']['id']}}
                first=await mcp.call_tool('request_lyric_approval',data)
                assert not first.is_error and first.structured_content['status']=='pending'
                assert ordinary.post('/api/v1/agent-lyric-reviews/requests/'+rid+'/accept').status_code==200
                result=await mcp.call_tool('get_lyric_review',{'request_id':rid})
                assert not result.is_error and result.structured_content['status']=='accepted'
                again=await mcp.call_tool('request_lyric_approval',data)
                assert again.structured_content==result.structured_content
        asyncio.run(exercise())
    finally:
        process.terminate();stdout,stderr=process.communicate(timeout=10);engine.dispose()
    assert READ not in stdout+stderr and WRITE not in stdout+stderr

def test_direct_rollback_and_stale_lyric(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    db,engine,ordinary,api,_,lyric=setup(tmp_path,monkeypatch)
    try:
        base='/api/v1/lyrics/'+lyric['id']; settings='/api/v1/agent-lyric-reviews/settings'
        ordinary.put(settings,json={'mode':'direct','expected_revision':0})
        data={'request_id':str(uuid4()),'expected_revision_id':lyric['current']['id']}
        with sqlite3.connect(db) as connection:
            connection.execute("CREATE TRIGGER fail_lyric_receipt BEFORE UPDATE ON agent_lyric_review_requests BEGIN SELECT RAISE(ABORT,'fail'); END")
        failure=TestClient(api.app,base_url='http://127.0.0.1:18766',client=('127.0.0.1',1234),raise_server_exceptions=False)
        assert failure.post(base+'/review',headers=auth(WRITE),json=data).status_code==500
        assert ordinary.get(base).json()['current']['id']==data['expected_revision_id']
        assert api.get('/api/v1/lyric-reviews/'+data['request_id'],headers=auth(READ)).status_code==404
        with sqlite3.connect(db) as connection: connection.execute('DROP TRIGGER fail_lyric_receipt')
        ordinary.put(settings,json={'mode':'review','expected_revision':1})
        assert api.post(base+'/review',headers=auth(WRITE),json=data).status_code==200
        assert ordinary.post(base+'/revisions',json={'expected_revision_id':data['expected_revision_id'],'title':'Změněný text','body':'Nové znění'}).status_code==200
        assert ordinary.post('/api/v1/agent-lyric-reviews/requests/'+data['request_id']+'/accept').status_code==409
    finally:engine.dispose()


def test_real_mcp_recovers_direct_lyric_after_interrupted_response(tmp_path,monkeypatch):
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

    _,engine,ordinary,_,_,lyric=setup(tmp_path,monkeypatch)
    assert ordinary.put('/api/v1/agent-lyric-reviews/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    script='''from pathlib import Path
import os,time
from newsrs import agent_lyric_review
original=agent_lyric_review.propose
def delay_after_commit(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('committed')
 time.sleep(2)
 return result
agent_lyric_review.propose=delay_after_commit
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    flag=tmp_path/'committed';env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_LYRICS_REVIEW_TOKEN=READ,
        NEWSRS_AGENT_LYRICS_APPROVE_TOKEN=WRITE,NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/lyric-reviews/policy',headers={'Authorization':'Bearer '+READ}),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Test service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_LYRICS_REVIEW_TOKEN':READ,
                 'NEWSRS_AGENT_LYRICS_APPROVE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'LYRICS_REVIEW,LYRICS_APPROVE'})
        async def exercise():
            async with Client(params) as mcp:
                rid=str(uuid4());request={'document_id':lyric['id'],'request':{'request_id':rid,'expected_revision_id':lyric['current']['id']}}
                pending=asyncio.create_task(mcp.call_tool('request_lyric_approval',request))
                for _ in range(100):
                    if flag.exists(): break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Committed request did not reach delay')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                result=await mcp.call_tool('get_lyric_review',{'request_id':rid})
                assert not result.is_error and result.structured_content['status']=='accepted'
                assert result.structured_content['changed'] is True
                repeated=await mcp.call_tool('request_lyric_approval',request)
                assert not repeated.is_error and repeated.structured_content==result.structured_content
                assert len(ordinary.get('/api/v1/lyrics/'+lyric['id']+'/revisions').json())==2
        asyncio.run(exercise())
    finally:
        process.terminate();stdout,stderr=process.communicate(timeout=10);engine.dispose()
    assert all(token not in stdout+stderr for token in (READ,WRITE))


def test_backup_rejects_forged_approval_receipt(tmp_path,monkeypatch):
    import pytest
    from newsrs.backup_bundle import BackupError
    db,engine,ordinary,api,_,lyric=setup(tmp_path,monkeypatch)
    try:
        ordinary.put('/api/v1/agent-lyric-reviews/settings',json={'mode':'direct','expected_revision':0})
        data={'request_id':str(uuid4()),'expected_revision_id':lyric['current']['id']}
        result=api.post('/api/v1/lyrics/'+lyric['id']+'/review',headers=auth(WRITE),json=data)
        assert result.status_code==200
        with sqlite3.connect(db) as connection:
            connection.execute('UPDATE lyric_revisions SET body=? WHERE id=?',('Podvržená verze',result.json()['result_revision_id']))
        with pytest.raises(BackupError,match='schvalování textů'):
            create_backup(tmp_path,tmp_path/'bad.zip')
    finally:engine.dispose()
