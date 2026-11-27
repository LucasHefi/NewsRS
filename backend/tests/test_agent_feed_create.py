from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

import pytest
from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from test_agent_audio_api import client, auth
from test_job_queue import fixture_queue

READ = 'n' * 43
WRITE = 'W' * 43

def setup(tmp_path, monkeypatch):
    db, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_FEEDS_WRITE_TOKEN', WRITE)
    return db, engine, ordinary, client()

def request():
    return {'request_id':str(uuid4()), 'title':'Nový zdroj', 'url':'https://example.org/new'}

def test_scope_concurrency_replay_and_restore(tmp_path, monkeypatch):
    db, engine, ordinary, agent = setup(tmp_path, monkeypatch)
    try:
        data = request(); url = '/api/v1/feed-creations'
        assert agent.post(url, json=data).status_code == 401
        assert agent.post(url, headers=auth(READ), json=data).status_code == 403
        assert agent.get(url+'/'+data['request_id'], headers=auth(WRITE)).status_code == 403
        assert agent.post(url, headers={**auth(WRITE),'Origin':'http://127.0.0.1'}, json=data).status_code == 403
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: agent.post(url, headers=auth(WRITE), json=data), range(2)))
        assert [r.status_code for r in replies] == [200,200] and replies[0].json() == replies[1].json()
        receipt = replies[0].json(); assert receipt['request_id'] == data['request_id']
        assert agent.get(url+'/'+data['request_id'], headers=auth(READ)).json() == receipt
        assert agent.post(url, headers=auth(WRITE), json={**data,'title':'Jiný'}).status_code == 409
        assert agent.post(url, headers=auth(WRITE), json={**data,'request_id':str(uuid4())}).status_code == 409
        assert agent.post(url, headers=auth(WRITE), json={**data,'request_id':'bad'}).status_code == 422
        assert agent.post(url, headers=auth(WRITE), json={**data,'request_id':str(uuid4()),'url':'https://user:pass@example.org/'}).status_code == 422
        assert ordinary.delete('/api/v1/feeds/'+data['request_id']).status_code == 204
        assert agent.post(url, headers=auth(WRITE), json=data).json() == receipt
        assert not any(feed['id']==data['request_id'] for feed in ordinary.get('/api/v1/feeds').json())
        archive = tmp_path/'feed.zip'; create_backup(tmp_path, archive)
        restored = tmp_path/'restored'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        assert agent.get(url+'/'+data['request_id'],headers=auth(READ)).json() == receipt
        assert agent.post(url,headers=auth(WRITE),json=data).json() == receipt
    finally: engine.dispose()

def test_atomic_failure_and_invalid_receipt_backup(tmp_path, monkeypatch):
    db, engine, ordinary, agent = setup(tmp_path, monkeypatch)
    try:
        data = request()
        with sqlite3.connect(db) as c:
            c.execute("CREATE TRIGGER fail_creation BEFORE INSERT ON agent_feed_creations BEGIN SELECT RAISE(ABORT,'failure'); END")
        assert agent.post('/api/v1/feed-creations', headers=auth(WRITE), json=data).status_code == 409
        assert not any(feed['id']==data['request_id'] for feed in ordinary.get('/api/v1/feeds').json())
        with sqlite3.connect(db) as c: c.execute('DROP TRIGGER fail_creation')
        assert agent.post('/api/v1/feed-creations',headers=auth(WRITE),json=data).status_code == 200
        with sqlite3.connect(db) as c: c.execute("UPDATE agent_feed_creations SET title='  ' WHERE id=?", (data['request_id'],))
        with pytest.raises(BackupError,match='založení zdrojů'): create_backup(tmp_path,tmp_path/'bad.zip')
    finally: engine.dispose()

def test_restore_0064_database(tmp_path, monkeypatch):
    db, engine, ordinary, _ = setup(tmp_path, monkeypatch); engine.dispose()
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
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0064_agent_alert_settings'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0064_agent_alert_settings')
    restored=tmp_path/'restored';restore_backup(archive,restored)
    with sqlite3.connect(restored/'newsrs.sqlite3') as c:
        assert c.execute('SELECT count(*) FROM agent_feed_creations').fetchone()[0] == 0
        assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0] == '0125_article_images'

def test_real_mcp_recover_interrupted_creation(tmp_path, monkeypatch):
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

    _, engine, ordinary, _ = setup(tmp_path, monkeypatch)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    backend = Path(__file__).resolve().parents[1]; marker = tmp_path/'committed'
    bootstrap = '''from pathlib import Path
import os,time
from newsrs import agent_feed_create
original=agent_feed_create.create
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_feed_create.create=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy(); env.update(PYTHONPATH=str(backend), NEWSRS_TEST_COMMITTED=str(marker))
    process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/feeds',headers=auth(READ)),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Agent service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend), 'NEWSRS_AGENT_AUDIO_PORT':str(port), 'NEWSRS_AGENT_NEWS_TOKEN':READ,
            'NEWSRS_AGENT_FEEDS_WRITE_TOKEN':WRITE, 'NEWSRS_MCP_ALLOWED_SCOPES':'NEWS,FEEDS_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                tools={item.name for item in (await mcp.list_tools()).tools}
                assert {'create_feed','get_feed_creation'} <= tools and 'decide_article' not in tools
                data=request(); pending=asyncio.create_task(mcp.call_tool('create_feed',{'request':data}))
                for _ in range(100):
                    if marker.exists(): break
                    await asyncio.sleep(.05)
                else: raise AssertionError('Source did not commit')
                pending.cancel()
                try: await pending
                except asyncio.CancelledError: pass
                found=await mcp.call_tool('get_feed_creation',{'request_id':data['request_id']})
                assert not found.is_error and found.structured_content['request_id']==data['request_id']
                again=await mcp.call_tool('create_feed',{'request':data})
                assert not again.is_error and again.structured_content==found.structured_content
                assert len([item for item in ordinary.get('/api/v1/feeds').json() if item['id']==data['request_id']])==1
        asyncio.run(exercise())
    finally:
        process.terminate(); out, err=process.communicate(timeout=10); engine.dispose()
    assert READ not in out+err and WRITE not in out+err


def test_agent_creation_schedules_refresh_and_replay_preserves_manual_choice(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    _, engine, ordinary, agent = setup(tmp_path, monkeypatch)
    try:
        data = request()
        before = datetime.now(timezone.utc)
        response = agent.post('/api/v1/feed-creations', headers=auth(WRITE), json=data)
        after = datetime.now(timezone.utc)
        assert response.status_code == 200
        feed = next(item for item in ordinary.get('/api/v1/feeds').json() if item['id'] == data['request_id'])
        assert feed['refresh_interval_minutes'] == 10
        scheduled = datetime.fromisoformat(feed['next_refresh_at'].replace('Z', '+00:00'))
        assert before + timedelta(minutes=10) <= scheduled <= after + timedelta(minutes=10)
        assert ordinary.patch('/api/v1/feeds/' + data['request_id'], json={'refresh_interval_minutes': None}).status_code == 200
        assert agent.post('/api/v1/feed-creations', headers=auth(WRITE), json=data).json() == response.json()
        unchanged = next(item for item in ordinary.get('/api/v1/feeds').json() if item['id'] == data['request_id'])
        assert unchanged['refresh_interval_minutes'] is None and unchanged['next_refresh_at'] is None
    finally:
        engine.dispose()


def test_agent_source_is_refreshed_when_due_after_database_reopen(tmp_path, monkeypatch):
    from datetime import datetime
    from newsrs.feed_scheduler import run_one
    from newsrs.rss_fetch import FeedResponse

    db, engine, ordinary, agent = setup(tmp_path, monkeypatch)
    try:
        existing = ordinary.get('/api/v1/feeds').json()[0]
        assert ordinary.patch('/api/v1/feeds/' + existing['id'], json={'refresh_interval_minutes': None}).status_code == 200
        data = request()
        fetched = []
        def fetch(url, **_kwargs):
            fetched.append(url)
            return FeedResponse(200, b'<rss><channel><item><guid>agent-one</guid><title>Test</title></item></channel></rss>', None, None, url)
        monkeypatch.setattr('newsrs.refresh.fetch_feed', fetch)
        assert agent.post('/api/v1/feed-creations', headers=auth(WRITE), json=data).status_code == 200
        assert fetched == []
        feed = next(item for item in ordinary.get('/api/v1/feeds').json() if item['id'] == data['request_id'])
        scheduled = datetime.fromisoformat(feed['next_refresh_at'].replace('Z', '+00:00'))
        engine.dispose()
        assert run_one(db, clock=lambda: scheduled) is True
        assert fetched == [data['url']]
        assert run_one(db, clock=lambda: scheduled) is False
        matches = [item for item in ordinary.get('/api/v1/articles').json() if item['feed_id'] == data['request_id']]
        assert len(matches) == 1
    finally:
        engine.dispose()
