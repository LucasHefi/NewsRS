from concurrent.futures import ThreadPoolExecutor
import sqlite3
import hashlib
from uuid import uuid4
from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue
from test_playlist import make_track

READ='p'*43
WRITE='w'*43


def setup(tmp_path,monkeypatch):
    db,engine,queue,spec,ordinary,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN',WRITE)
    tracks=[make_track(tmp_path,queue,spec,'changes-'+str(i)) for i in range(2)]
    for track in tracks:assert ordinary.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
    return db,engine,ordinary,client(),tracks


def test_direct_add_replay_review_remove_and_backup(tmp_path,monkeypatch):
    _,engine,ordinary,api,tracks=setup(tmp_path,monkeypatch)
    try:
        url='/api/v1/playlist/entry-requests'
        request={'request_id':str(uuid4()),'expected_revision':0,'action':'add','artifact_id':tracks[0],'expected_sha256':hashlib.sha256((tmp_path/'music-artifacts'/f'{tracks[0]}.wav').read_bytes()).hexdigest()}
        assert api.post(url,headers=auth(READ),json=request).status_code==403
        with ThreadPoolExecutor(max_workers=2) as pool:responses=list(pool.map(lambda _:api.post(url,headers=auth(WRITE),json=request),range(2)))
        assert all(r.status_code==200 for r in responses),[r.text for r in responses]
        receipt=responses[0].json();assert receipt==responses[1].json() and receipt['status']=='accepted' and receipt['result_revision']==1
        assert api.get(url+'/'+request['request_id'],headers=auth(READ)).json()==receipt
        assert api.post(url,headers=auth(WRITE),json={**request,'artifact_id':tracks[1]}).status_code==409
        entries=ordinary.get('/api/v1/playlist').json()['entries'];assert len(entries)==1
        assert ordinary.put('/api/v1/agent-playlist-entries/settings',json={'mode':'review','expected_revision':0}).status_code==200
        assert api.post('/api/v1/playlist/entries',headers=auth(WRITE),json={'artifact_id':tracks[1],'expected_revision':1}).status_code==409
        remove={'request_id':str(uuid4()),'expected_revision':1,'action':'remove','entry_id':entries[0]['id']}
        pending=api.post(url,headers=auth(WRITE),json=remove);assert pending.status_code==200 and pending.json()['status']=='pending'
        assert len(ordinary.get('/api/v1/playlist').json()['entries'])==1
        assert api.post('/api/v1/playlist/entries/'+entries[0]['id']+'/remove',headers=auth(WRITE),json={'expected_revision':1}).status_code==409
        user='/api/v1/agent-playlist-entries/requests/'+remove['request_id']
        result=ordinary.post(user+'/accept');assert result.status_code==200 and result.json()['result_revision']==2
        assert ordinary.post(user+'/accept').json()==result.json()
        assert ordinary.post(user+'/reject').status_code==409
        assert ordinary.get('/api/v1/playlist').json()['entries']==[]
        archive=tmp_path/'backup.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored));assert ordinary.get(user).json()==result.json()
    finally:engine.dispose()


def test_review_add_rechecks_file_and_version(tmp_path,monkeypatch):
    _,engine,ordinary,api,tracks=setup(tmp_path,monkeypatch)
    try:
        ordinary.put('/api/v1/agent-playlist-entries/settings',json={'mode':'review','expected_revision':0})
        url='/api/v1/playlist/entry-requests';req={'request_id':str(uuid4()),'expected_revision':0,'action':'add','artifact_id':tracks[0],'expected_sha256':hashlib.sha256((tmp_path/'music-artifacts'/f'{tracks[0]}.wav').read_bytes()).hexdigest()}
        assert api.post(url,headers=auth(WRITE),json=req).status_code==200
        audio=tmp_path/'music-artifacts'/f'{tracks[0]}.wav';raw=audio.read_bytes();audio.write_bytes(raw[:-1]+b'\x03')
        user='/api/v1/agent-playlist-entries/requests/'+req['request_id']
        assert ordinary.post(user+'/accept').status_code==409
        audio.write_bytes(raw)
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute('UPDATE music_artifacts SET sha256=? WHERE id=?',('f'*64,tracks[0]))
        assert ordinary.post(user+'/accept').status_code==409
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute('UPDATE music_artifacts SET sha256=? WHERE id=?',(hashlib.sha256(raw).hexdigest(),tracks[0]))
        assert ordinary.post('/api/v1/playlist/entries',json={'artifact_id':tracks[1],'expected_revision':0}).status_code==201
        assert ordinary.post(user+'/accept').status_code==409
        assert ordinary.post(user+'/reject').json()['status']=='rejected'
    finally:engine.dispose()


def test_reorder_noop_competing_resolution_and_stale_policy(tmp_path,monkeypatch):
    _,engine,ordinary,api,tracks=setup(tmp_path,monkeypatch)
    try:
        for revision,track in enumerate(tracks):assert ordinary.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':revision}).status_code==201
        ids=[e['id'] for e in ordinary.get('/api/v1/playlist').json()['entries']];url='/api/v1/playlist/entry-requests'
        noop={'request_id':str(uuid4()),'expected_revision':2,'action':'reorder','entry_ids':ids}
        response=api.post(url,headers=auth(WRITE),json=noop);assert response.status_code==200 and response.json()['changed'] is False and response.json()['result_revision']==2
        assert ordinary.put('/api/v1/agent-playlist-entries/settings',json={'mode':'review','expected_revision':0}).status_code==200
        req={'request_id':str(uuid4()),'expected_revision':2,'action':'reorder','entry_ids':ids[::-1]}
        assert api.post(url,headers=auth(WRITE),json=req).status_code==200
        user='/api/v1/agent-playlist-entries/requests/'+req['request_id']
        ordinary.put('/api/v1/agent-playlist-entries/settings',json={'mode':'direct','expected_revision':1})
        ordinary.put('/api/v1/agent-playlist-entries/settings',json={'mode':'review','expected_revision':2})
        assert ordinary.post(user+'/accept').status_code==409
        assert ordinary.post(user+'/reject').status_code==200
        req['request_id']=str(uuid4());assert api.post(url,headers=auth(WRITE),json=req).status_code==200
        user='/api/v1/agent-playlist-entries/requests/'+req['request_id']
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda action:ordinary.post(user+'/'+action),['accept','reject']))
        assert sorted(r.status_code for r in results)==[200,409]
        result=ordinary.get(user).json();playlist=ordinary.get('/api/v1/playlist').json()
        assert (result['status'],playlist['revision']) in [('accepted',3),('rejected',2)]
        assert api.put('/api/v1/playlist/order',headers=auth(WRITE),json={'entry_ids':ids,'expected_revision':playlist['revision']}).status_code==409
    finally:engine.dispose()


def test_restore_prior_schema(tmp_path,monkeypatch):
    db,engine,ordinary,_,_=setup(tmp_path,monkeypatch);engine.dispose()
    with sqlite3.connect(db) as connection:
        connection.execute('DROP TABLE agent_obs_scene_create_requests');connection.execute('DROP TABLE agent_obs_scene_create_policy');connection.execute('DROP TABLE agent_obs_vst_dialog_policy');connection.execute('DROP TABLE agent_obs_vst_requests');connection.execute('DROP TABLE agent_obs_vst_policy');connection.execute('DROP TABLE agent_job_cancellations');connection.execute('DROP TABLE agent_prompt_creations');connection.execute('DROP TABLE agent_stream_edit_receipts');connection.execute('DROP TABLE agent_lyric_edit_receipts');connection.execute('DROP TABLE agent_scene_library_requests');connection.execute('DROP TABLE agent_scene_library_policy');connection.execute('DROP TABLE agent_library_creations');connection.execute('DROP TABLE creation_set_imports')
        for table in ('agent_vst3_live_check_requests','agent_vst3_live_check_policy','agent_vst3_snapshot_delete_requests','agent_vst3_snapshot_delete_policy','agent_engine_import_requests','agent_engine_import_policy','agent_model_partial_discard_requests','agent_model_partial_discard_policy','agent_manual_transfer_cancel_requests','agent_manual_transfer_cancel_policy','agent_provider_change_requests','agent_provider_change_policy','agent_session_requests','agent_session_policy','agent_model_removal_requests','agent_model_removal_policy','agent_visual_control_requests','agent_visual_control_policy','agent_model_license_requests','agent_backup_restores','agent_backup_verifications','agent_backup_creations','agent_vst3_preview_requests','agent_vst3_preview_policy','agent_vst3_recovery_requests','agent_vst3_recovery_policy','agent_vst3_render_requests','agent_vst3_render_policy','agent_vst3_scan_requests','agent_vst3_scan_policy','agent_vst3_setting_requests','agent_visual_delete_requests','agent_visual_delete_policy','agent_visual_imports'):
            connection.execute(f'DROP TABLE {table}')
        connection.execute('DROP TABLE agent_music_start_requests');connection.execute('DROP TABLE agent_music_start_policy');connection.execute('DROP TABLE agent_model_verify_requests');connection.execute('DROP TABLE agent_model_selection_requests');connection.execute('DROP TABLE agent_model_selection_policy');connection.execute('DROP TABLE agent_hls_control_requests');connection.execute('DROP TABLE agent_hls_control_policy');connection.execute('DROP TABLE agent_local_start_requests')
        connection.execute('DROP TABLE idle_player_presence')
        connection.execute('DROP TABLE idle_player_epoch')
        connection.execute('DROP TABLE agent_local_control_requests')
        connection.execute('DROP TABLE agent_local_control_policy')
        connection.execute('DROP TABLE local_player_report')
        connection.execute('DROP TABLE agent_feed_conflict_requests')
        connection.execute('DROP TABLE agent_feed_conflict_policy')
        connection.execute('DROP TABLE agent_opml_requests')
        connection.execute('DROP TABLE agent_opml_policy')
        connection.execute('DROP TABLE agent_feed_delete_requests')
        connection.execute('DROP TABLE agent_feed_delete_policy')
        connection.execute('DROP TABLE agent_feed_refresh_requests')
        connection.execute('DROP TABLE agent_feed_refresh_policy')
        connection.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_memory_percent')
        connection.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_percent')
        connection.execute('DROP TABLE agent_prompt_imports')
        connection.execute('DROP TABLE agent_feed_rule_requests')
        connection.execute('DROP TABLE agent_feed_rule_policy')
        connection.execute('DROP TABLE agent_feed_update_requests')
        connection.execute('DROP TABLE agent_feed_update_policy')
        connection.execute('DROP TRIGGER feed_configuration_version_changed')
        connection.execute('DROP TABLE feed_configuration_versions')
        connection.execute('DROP TABLE agent_feed_creations')
        connection.execute('DROP TABLE agent_alert_settings_requests')
        connection.execute('DROP TABLE agent_obs_sync_requests')
        connection.execute('DROP TABLE agent_obs_sync_policy')
        connection.execute('DROP TABLE agent_scene_control_requests')
        connection.execute('DROP TABLE agent_scene_control_policy')
        connection.execute('DROP TABLE agent_stream_control_requests')
        connection.execute('DROP TABLE agent_stream_control_policy')
        connection.execute('DROP TABLE agent_obs_video_requests')
        connection.execute('DROP TABLE agent_obs_video_policy')
        connection.execute('DROP TABLE agent_lyric_review_requests')
        connection.execute('DROP TABLE agent_lyric_review_policy')
        connection.execute('DROP TABLE agent_playlist_entry_requests');connection.execute('DROP TABLE agent_playlist_entry_policy')
        connection.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');connection.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');connection.execute('DROP TABLE IF EXISTS song_wizard_runs');connection.execute('DROP TABLE IF EXISTS local_lyric_receipts');connection.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');connection.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');connection.execute('DROP TABLE IF EXISTS agent_backup_uploads');connection.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');connection.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');connection.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');connection.execute("UPDATE alembic_version SET version_num='0057_agent_article_review'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0057_agent_article_review')
    restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get('/api/v1/agent-playlist-entries/settings').json()=={'revision':0,'mode':'direct'}


def test_real_mcp_recovers_add_after_interrupted_response(tmp_path,monkeypatch):
    import asyncio
    import os
    from pathlib import Path
    import socket
    import subprocess
    import sys
    import time
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,_,_,tracks=setup(tmp_path,monkeypatch)
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    script='''from pathlib import Path
import os,time
from newsrs import agent_playlist_changes
original=agent_playlist_changes.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('committed')
 time.sleep(2)
 return result
agent_playlist_changes.submit=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    flag=tmp_path/'committed';env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_PLAYLIST_TOKEN=READ,
        NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN=WRITE,NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/playlist',headers={'Authorization':'Bearer '+READ}),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Test service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_PLAYLIST_TOKEN':READ,
                 'NEWSRS_AGENT_PLAYLIST_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'PLAYLIST,PLAYLIST_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                rid=str(uuid4());sha=hashlib.sha256((tmp_path/'music-artifacts'/f'{tracks[0]}.wav').read_bytes()).hexdigest()
                args={'request':{'request_id':rid,'action':'add','artifact_id':tracks[0],'expected_sha256':sha,'expected_revision':0}}
                pending=asyncio.create_task(mcp.call_tool('playlist_request_entry_change',args))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Committed request did not reach delay')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('playlist_get_entry_request',{'request_id':rid})
                assert not result.is_error and result.structured_content['status']=='accepted' and result.structured_content['result_revision']==1
                repeated=await mcp.call_tool('playlist_request_entry_change',args)
                assert not repeated.is_error and repeated.structured_content==result.structured_content
                current=(await mcp.call_tool('playlist_list',{})).structured_content
                assert current['revision']==1 and len(current['entries'])==1
        asyncio.run(exercise())
    finally:
        process.terminate();stdout,stderr=process.communicate(timeout=10);engine.dispose()
    assert all(token not in stdout+stderr for token in (READ,WRITE))
