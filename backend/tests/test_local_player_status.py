import sqlite3
from uuid import uuid4
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.backup_bundle import create_backup,restore_backup

READ='R'*43
PLAY='P'*43

def test_report_pause_staleness_scopes_and_restore(tmp_path,monkeypatch):
    database,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_TOKEN',PLAY);agent=client()
    try:
        artifact=make_track(tmp_path,queue,spec,'local-player')
        assert ui.post(f'/api/v1/tracks/{artifact}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
        entry=ui.post('/api/v1/playlist/entries',json={'artifact_id':artifact,'expected_revision':0}).json()['entries'][0]['id']
        path='/api/v1/playback/local-status';assert agent.get(path,headers=auth(PLAY)).status_code==403
        assert agent.get(path,headers=auth(READ)).json()=={'reported':None}
        token=ui.post('/api/v1/playback/lease/acquire').json()['token']
        sample={'player_id':str(uuid4()),'phase':'playing','entry_id':entry,'transition':1,'position_seconds':4.5,'duration_seconds':10.0}
        assert agent.post('/api/v1/playback/lease/heartbeat',headers=auth(PLAY),json={'token':token,'entry_id':entry,'local_player':sample}).status_code==422
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':'a'*43,'entry_id':entry,'local_player':sample}).status_code==409
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'entry_id':entry,'local_player':sample}).status_code==200
        status=agent.get(path,headers=auth(READ));assert status.headers['cache-control']=='private, no-store'
        reported=status.json()['reported'];assert all(reported[k]==v for k,v in sample.items()) and reported['title']=='Píseň'
        assert reported['buffering'] is None  # Older clients do not report this observation.
        sample['buffering']=True
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'entry_id':entry,'local_player':sample}).status_code==200
        assert agent.get(path,headers=auth(READ)).json()['reported']['buffering'] is True
        sample['buffering']=False
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'entry_id':entry,'local_player':sample}).status_code==200
        assert agent.get(path,headers=auth(READ)).json()['reported']['buffering'] is False
        sample.update(phase='paused',transition=2,position_seconds=None,duration_seconds=None)
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'local_player':sample}).status_code==200
        assert agent.get(path,headers=auth(READ)).json()['reported']['phase']=='paused'
        assert agent.get('/api/v1/playback/status',headers=auth(READ)).json()=={'reported':None}
        archive=tmp_path/'player.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as c:
            assert c.execute('SELECT count(*) FROM local_player_report').fetchone()[0]==0
            assert c.execute('SELECT count(*) FROM playlist_playback_lease').fetchone()[0]==0
        with sqlite3.connect(database) as c:c.execute('UPDATE local_player_report SET reported_at=reported_at-10')
        assert agent.get(path,headers=auth(READ)).json()=={'reported':None}
        assert ui.post('/api/v1/playback/lease/release',json={'token':token}).json()['released']
        assert agent.get(path,headers=auth(READ)).json()=={'reported':None}
    finally:engine.dispose()

def test_rejects_inconsistent_and_nonfinite_reports(tmp_path,monkeypatch):
    _,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch)
    try:
        artifact=make_track(tmp_path,queue,spec,'report-validation');ui.post(f'/api/v1/tracks/{artifact}/decisions',json={'decision':'approved','expected_sequence':0})
        entry=ui.post('/api/v1/playlist/entries',json={'artifact_id':artifact,'expected_revision':0}).json()['entries'][0]['id'];token=ui.post('/api/v1/playback/lease/acquire').json()['token']
        sample={'player_id':str(uuid4()),'phase':'playing','entry_id':entry,'transition':1,'position_seconds':None,'duration_seconds':None}
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'local_player':sample}).status_code==422
        sample.update(phase='paused',position_seconds=50.0,duration_seconds=10.0)
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'local_player':sample}).status_code==422
        sample.update(position_seconds=None,duration_seconds=None,buffering=True)
        assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'local_player':sample}).status_code==422
    finally:engine.dispose()

def test_real_mcp_reads_local_report(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    database,engine,queue,spec,ui,*_=fixture_queue(tmp_path,monkeypatch);monkeypatch.setenv('NEWSRS_AGENT_PLAYBACK_READ_TOKEN',READ)
    artifact=make_track(tmp_path,queue,spec,'mcp-local');ui.post(f'/api/v1/tracks/{artifact}/decisions',json={'decision':'approved','expected_sequence':0})
    entry=ui.post('/api/v1/playlist/entries',json={'artifact_id':artifact,'expected_revision':0}).json()['entries'][0]['id']
    token=ui.post('/api/v1/playback/lease/acquire').json()['token'];sample={'player_id':str(uuid4()),'phase':'playing','entry_id':entry,'transition':2,'position_seconds':1.0,'duration_seconds':10.0,'buffering':True}
    assert ui.post('/api/v1/playback/lease/heartbeat',json={'token':token,'entry_id':entry,'local_player':sample}).status_code==200
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    process=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers','--no-access-log'],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/playback/local-status',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_PLAYBACK_READ_TOKEN':READ,'NEWSRS_MCP_ALLOWED_SCOPES':'PLAYBACK_READ'})
        async def exercise():
            async with Client(params) as mcp:
                result=await mcp.call_tool('get_local_player_status',{})
                assert not result.is_error and result.structured_content['reported']['phase']=='playing'
                assert result.structured_content['reported']['player_id']==sample['player_id']
                assert result.structured_content['reported']['position_seconds']==1.0
                assert result.structured_content['reported']['buffering'] is True
                context=await mcp.call_tool('get_local_control_context',{})
                assert not context.is_error and context.structured_content['buffering'] is True
                assert context.structured_content['entry_id']==entry
        asyncio.run(exercise())
    finally:
        process.terminate();out,err=process.communicate(timeout=10);engine.dispose()
    assert READ not in out+err and token not in out+err

def test_restore_0110_adds_buffering_column(tmp_path,monkeypatch):
    from newsrs.migrate import upgrade_database
    database,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    engine.dispose()
    with sqlite3.connect(database) as c:
        c.execute('ALTER TABLE local_player_report DROP COLUMN buffering')
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0110_agent_obs_scene_create'")
    archive=tmp_path/'old-0110.zip'
    create_backup(tmp_path,archive,source_schema='0110_agent_obs_scene_create')
    upgrade_database(database)
    with sqlite3.connect(database) as c:
        assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert 'buffering' in {row[1] for row in c.execute('PRAGMA table_info(local_player_report)')}
        assert c.execute('SELECT count(*) FROM feeds').fetchone()[0]==1
    restore_backup(archive,tmp_path/'restored-0110')
    with sqlite3.connect(tmp_path/'restored-0110'/'newsrs.sqlite3') as c:
        assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert 'buffering' in {row[1] for row in c.execute('PRAGMA table_info(local_player_report)')}
        assert c.execute('SELECT count(*) FROM local_player_report').fetchone()[0]==0

def test_mcp_discards_delayed_and_future_reports(monkeypatch):
    from newsrs import mcp_audio_server as bridge
    report={'player_id':str(uuid4()),'entry_id':str(uuid4()),'phase':'paused','transition':1,'position_seconds':None,'duration_seconds':None,'reported_at':1000.0,'title':'Píseň','source_title':'Zdroj'}
    monkeypatch.setattr(bridge,'_json_response',lambda *args:bridge.LocalPlayerStatus.model_validate({'reported':report}))
    monkeypatch.setattr(bridge.time,'time',lambda:1009.1)
    assert bridge.get_local_player_status().reported is None
    monkeypatch.setattr(bridge.time,'time',lambda:999.9)
    assert bridge.get_local_player_status().reported is None
    monkeypatch.setattr(bridge.time,'time',lambda:1008.9)
    assert bridge.get_local_player_status().reported is not None

def test_restore_0073_creates_empty_local_report(tmp_path,monkeypatch):
    database,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    engine.dispose()
    with sqlite3.connect(database) as c:
        c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('DROP TABLE agent_hls_control_requests');c.execute('DROP TABLE agent_hls_control_policy');c.execute('DROP TABLE agent_local_start_requests')
        c.execute('DROP TABLE idle_player_presence')
        c.execute('DROP TABLE idle_player_epoch')
        c.execute('DROP TABLE agent_local_control_requests')
        c.execute('DROP TABLE agent_local_control_policy')
        c.execute('DROP TABLE local_player_report')
        c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0073_agent_feed_conflict'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0073_agent_feed_conflict');restore_backup(archive,tmp_path/'restored-old')
    with sqlite3.connect(tmp_path/'restored-old'/'newsrs.sqlite3') as c:
        assert c.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert c.execute('SELECT count(*) FROM local_player_report').fetchone()[0]==0
