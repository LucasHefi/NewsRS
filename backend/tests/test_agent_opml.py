from concurrent.futures import ThreadPoolExecutor
import base64
from hashlib import sha256
import sqlite3
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from newsrs.backup_bundle import BackupError,create_backup,restore_backup
from test_agent_audio_api import client,auth
from test_job_queue import fixture_queue

READ='o'*43
WRITE='O'*43
FEEDS='W'*43
DOC='<opml><body><outline text="Nový" xmlUrl="https://example.org/new"/><outline text="Duplicitní" xmlUrl="https://example.org/rss"/><outline xmlUrl="file:///tmp/no"/></body></opml>'

def setup(tmp_path,monkeypatch):
    db,engine,_,_,ordinary,feed,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_OPML_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_OPML_WRITE_TOKEN',WRITE);monkeypatch.setenv('NEWSRS_AGENT_FEEDS_WRITE_TOKEN',FEEDS)
    return db,engine,ordinary,client()

def test_review_conflicts_replay_and_atomicity(tmp_path,monkeypatch):
    db,engine,ui,agent=setup(tmp_path,monkeypatch)
    try:
        data={'content':DOC,'request_id':str(uuid4())}
        assert agent.post('/api/v1/opml/requests',json=data,headers=auth(FEEDS)).status_code==403
        preview=agent.post('/api/v1/opml/preview',json={'content':DOC},headers=auth(READ)).json()
        assert preview['skipped']==1 and [x['exists'] for x in preview['entries']]==[False,True]
        first=agent.post('/api/v1/opml/requests',json=data,headers=auth(WRITE));assert first.status_code==200 and first.json()['status']=='pending'
        assert first.json()['snapshot']==preview
        assert agent.post('/api/v1/opml/requests',json=data,headers=auth(WRITE)).json()==first.json()
        assert agent.post('/api/v1/opml/requests',json={**data,'content':'<opml><body/></opml>'},headers=auth(WRITE)).status_code==409
        path='/api/v1/agent-opml/requests/'+data['request_id']
        with sqlite3.connect(db) as c:c.execute("CREATE TRIGGER fail_opml_accept BEFORE UPDATE OF status ON agent_opml_requests BEGIN SELECT RAISE(ABORT,'failure'); END")
        assert TestClient(ui.app,raise_server_exceptions=False).post(path+'/accept').status_code==500
        assert not any(x['url']=='https://example.org/new' for x in ui.get('/api/v1/feeds').json())
        with sqlite3.connect(db) as c:c.execute('DROP TRIGGER fail_opml_accept')
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:ui.post(path+'/accept'),range(2)))
        assert all(x.status_code==200 for x in results) and results[0].json()==results[1].json()
        assert results[0].json()['result']['added']==1 and results[0].json()['result']['skipped']==2
        assert agent.post('/api/v1/opml/requests',json=data,headers=auth(WRITE)).json()==results[0].json()
        assert agent.get('/api/v1/opml/requests/'+data['request_id'],headers=auth(READ)).json()==results[0].json()
        archive=tmp_path/'opml.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path/'restored'))
        assert agent.get('/api/v1/opml/requests/'+data['request_id'],headers=auth(READ)).json()==results[0].json()
    finally:engine.dispose()

def test_stale_direct_export_and_invalid(tmp_path,monkeypatch):
    db,engine,ui,agent=setup(tmp_path,monkeypatch)
    try:
        data={'content':DOC,'request_id':str(uuid4())}
        assert agent.post('/api/v1/opml/requests',headers=auth(WRITE),json=data).status_code==200
        assert ui.post('/api/v1/feeds',json={'title':'Jiný','url':'https://example.org/new'}).status_code==201
        assert ui.post('/api/v1/agent-opml/requests/'+data['request_id']+'/accept').status_code==409
        assert ui.put('/api/v1/agent-opml/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        next_data={'content':'<opml><body><outline text="Další" xmlUrl="https://example.org/second"/></body></opml>','request_id':str(uuid4())}
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:agent.post('/api/v1/opml/requests',headers=auth(WRITE),json=next_data),range(2)))
        assert all(x.status_code==200 for x in results) and results[0].json()==results[1].json() and results[0].json()['result']['added']==1
        export=agent.get('/api/v1/opml/export',headers=auth(READ)).json();raw=base64.b64decode(export['base64']);assert sha256(raw).hexdigest()==export['sha256'] and b'example.org/second' in raw
        assert agent.get('/api/v1/opml/export?offset=1',headers=auth(READ)).status_code==422
        assert agent.get('/api/v1/opml/export?expected_hash='+'a'*64,headers=auth(READ)).status_code==409
        assert agent.post('/api/v1/opml/preview',headers=auth(READ),json={'content':'<!DOCTYPE opml><opml><body/></opml>'}).status_code==422
        with sqlite3.connect(db) as c:c.execute("UPDATE agent_opml_requests SET snapshot_json='{}' WHERE id=?",(data['request_id'],))
        with pytest.raises(BackupError,match='OPML'):create_backup(tmp_path,tmp_path/'bad.zip')
    finally:engine.dispose()

def test_0071_backup_and_policy_staleness(tmp_path,monkeypatch):
    db,engine,ui,agent=setup(tmp_path,monkeypatch)
    try:
        data={'content':DOC,'request_id':str(uuid4())}
        assert agent.post('/api/v1/opml/requests',headers=auth(WRITE),json=data).status_code==200
        assert ui.put('/api/v1/agent-opml/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        path='/api/v1/agent-opml/requests/'+data['request_id']
        assert ui.post(path+'/accept').status_code==409
        assert ui.post(path+'/reject').json()['status']=='rejected'
        with sqlite3.connect(db) as c:
            c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy');c.execute('DROP TABLE agent_local_start_requests')
            c.execute('DROP TABLE idle_player_presence')
            c.execute('DROP TABLE idle_player_epoch')
            c.execute('DROP TABLE agent_local_control_requests')
            c.execute('DROP TABLE agent_local_control_policy')
            c.execute('DROP TABLE local_player_report')
            c.execute('DROP TABLE agent_feed_conflict_requests')
            c.execute('DROP TABLE agent_feed_conflict_policy')
            c.execute('DROP TABLE agent_opml_requests');c.execute('DROP TABLE agent_opml_policy')
            c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0071_agent_feed_delete'")
        engine.dispose();archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0071_agent_feed_delete');restore_backup(archive,tmp_path/'old-restored')
        with sqlite3.connect(tmp_path/'old-restored'/'newsrs.sqlite3') as c:
            assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
            assert c.execute('SELECT count(*) FROM agent_opml_requests').fetchone()[0]==0
    finally:engine.dispose()

def test_real_mcp_recovers_interrupted_import(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    db,engine,ui,_=setup(tmp_path,monkeypatch)
    assert ui.put('/api/v1/agent-opml/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    data={'content':DOC,'request_id':str(uuid4())}
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    bootstrap='''from pathlib import Path
import os,time
from newsrs import agent_opml
original=agent_opml.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('done')
 time.sleep(2)
 return result
agent_opml.submit=delayed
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
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/opml/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OPML_READ_TOKEN':READ,
            'NEWSRS_AGENT_OPML_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'OPML_READ,OPML_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                assert (await mcp.call_tool('get_opml_policy',{})).structured_content=={'revision':1,'mode':'direct'}
                preview=await mcp.call_tool('preview_opml_import',{'request':{'content':DOC}})
                assert not preview.is_error and preview.structured_content['skipped']==1
                pending=asyncio.create_task(mcp.call_tool('request_opml_import',{'request':data}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Request did not commit')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_opml_import',{'request_id':data['request_id']})
                assert not result.is_error and result.structured_content['status']=='accepted'
                repeat=await mcp.call_tool('request_opml_import',{'request':data})
                assert not repeat.is_error and repeat.structured_content==result.structured_content
                export=await mcp.call_tool('export_opml_sources',{})
                assert not export.is_error and b'example.org/new' in base64.b64decode(export.structured_content['base64'])
        asyncio.run(exercise())
        with sqlite3.connect(db) as c:
            assert c.execute('SELECT count(*) FROM agent_opml_requests').fetchone()[0]==1
            assert c.execute("SELECT count(*) FROM feeds WHERE url='https://example.org/new'").fetchone()[0]==1
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and WRITE not in out+err

def test_export_multiple_chunks_rejects_changed_source_list(tmp_path,monkeypatch):
    from datetime import datetime,timezone
    db,engine,ui,agent=setup(tmp_path,monkeypatch)
    try:
        stamp=datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(db) as c:
            c.executemany('INSERT INTO feeds(id,title,url,enabled,created_at,updated_at) VALUES(?,?,?,?,?,?)',
                [(str(uuid4()),'Dlouhý název '+str(i)+'x'*250,'https://example.org/extra/'+str(i),1,stamp,stamp) for i in range(750)])
        first=agent.get('/api/v1/opml/export',headers=auth(READ)).json()
        assert first['next_offset']==256*1024 and first['total_bytes']>first['next_offset']
        second=agent.get('/api/v1/opml/export',headers=auth(READ),params={'offset':first['next_offset'],'expected_hash':first['sha256']}).json()
        assert second['offset']==first['next_offset']
        assert ui.post('/api/v1/feeds',json={'title':'Změna','url':'https://example.org/change'}).status_code==201
        assert agent.get('/api/v1/opml/export',headers=auth(READ),params={'offset':first['next_offset'],'expected_hash':first['sha256']}).status_code==409
    finally:engine.dispose()


@pytest.mark.parametrize('mode', ['review', 'direct'])
def test_agent_import_schedules_only_new_sources_and_replay_preserves_settings(tmp_path, monkeypatch, mode):
    from datetime import datetime, timedelta, timezone

    _, engine, ui, agent = setup(tmp_path, monkeypatch)
    try:
        existing = next(item for item in ui.get('/api/v1/feeds').json() if item['url'] == 'https://example.org/rss')
        assert ui.patch('/api/v1/feeds/' + existing['id'], json={'refresh_interval_minutes': None}).status_code == 200
        if mode == 'direct':
            assert ui.put('/api/v1/agent-opml/settings', json={'mode': 'direct', 'expected_revision': 0}).status_code == 200
        data = {'content': DOC, 'request_id': str(uuid4())}
        before = datetime.now(timezone.utc)
        result = agent.post('/api/v1/opml/requests', json=data, headers=auth(WRITE))
        assert result.status_code == 200
        if mode == 'review':
            assert result.json()['status'] == 'pending'
            assert not any(item['url'] == 'https://example.org/new' for item in ui.get('/api/v1/feeds').json())
            result = ui.post('/api/v1/agent-opml/requests/' + data['request_id'] + '/accept')
        after = datetime.now(timezone.utc)
        assert result.status_code == 200 and result.json()['status'] == 'accepted'
        feeds = {item['url']: item for item in ui.get('/api/v1/feeds').json()}
        assert feeds[existing['url']]['refresh_interval_minutes'] is None
        new = feeds['https://example.org/new']
        assert new['refresh_interval_minutes'] == 10
        scheduled = datetime.fromisoformat(new['next_refresh_at'].replace('Z', '+00:00'))
        assert before + timedelta(minutes=10) <= scheduled <= after + timedelta(minutes=10)
        assert ui.patch('/api/v1/feeds/' + new['id'], json={'refresh_interval_minutes': None}).status_code == 200
        assert agent.post('/api/v1/opml/requests', json=data, headers=auth(WRITE)).json() == result.json()
        replayed = next(item for item in ui.get('/api/v1/feeds').json() if item['id'] == new['id'])
        assert replayed['refresh_interval_minutes'] is None and replayed['next_refresh_at'] is None
    finally:
        engine.dispose()
