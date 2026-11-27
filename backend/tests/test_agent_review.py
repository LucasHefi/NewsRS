from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor

from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth
from test_agent_tracks import setup, READ, WRITE

REVIEW = 'e' * 43


def test_review_permissions_retry_staleness_and_backup(tmp_path, monkeypatch):
    _, engine, _, ordinary, api, track, _, _ = setup(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_REVIEW_TOKEN', REVIEW)
    try:
        assert ordinary.get('/api/v1/agent-reviews/settings').json() == {'revision': 0, 'track_decisions': 'direct'}
        assert ordinary.put('/api/v1/agent-reviews/settings', json={'expected_revision': 0, 'track_decisions': 'review'}).json()['revision'] == 1
        assert ordinary.put('/api/v1/agent-reviews/settings', json={'expected_revision': 0, 'track_decisions': 'direct'}).status_code == 409
        base = f'/api/v1/tracks/{track}'
        context = api.get(base + '/decision-context', headers=auth(READ)).json()
        body = {'decision': 'approved', 'expected_sequence': 0, 'expected_sha256': context['sha256']}
        assert api.get('/api/v1/track-reviews/policy', headers=auth(WRITE)).status_code == 403
        assert api.get('/api/v1/track-reviews/policy', headers=auth(REVIEW)).json()['track_decisions'] == 'review'
        assert api.post(base + '/decision', headers=auth(WRITE), json=body).status_code == 409
        rid = str(uuid4()); proposal = {**body, 'request_id': rid}
        assert api.post(base + '/review', headers=auth(REVIEW), json=proposal).status_code == 403
        result = api.post(base + '/review', headers=auth(WRITE), json=proposal)
        assert result.status_code == 200 and result.json()['status'] == 'pending'
        assert api.post(base + '/review', headers=auth(WRITE), json=proposal).json() == result.json()
        assert api.post(base + '/review', headers=auth(WRITE), json={**proposal, 'decision': 'rejected'}).status_code == 409
        assert api.get('/api/v1/track-reviews/' + rid, headers=auth(REVIEW)).json()['status'] == 'pending'
        user_url = '/api/v1/agent-reviews/requests/' + rid
        accepted = ordinary.post(user_url + '/accept')
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()['status'] == 'accepted' and accepted.json()['result_sequence'] == 1
        assert ordinary.post(user_url + '/accept').json() == accepted.json()
        assert ordinary.post(user_url + '/reject').status_code == 409
        assert api.get('/api/v1/track-reviews/' + rid, headers=auth(REVIEW)).json() == accepted.json()
        assert ordinary.get(base + '/decisions').json()[0]['origin'] == 'agent'
        archive = tmp_path / 'saved.zip'; create_backup(tmp_path, archive)
        restored = tmp_path / 'restored'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert ordinary.get(user_url).json() == accepted.json()
        assert ordinary.get('/api/v1/agent-reviews/settings').json()['track_decisions'] == 'review'
    finally:
        engine.dispose()


def test_review_policy_change_and_competing_resolution(tmp_path, monkeypatch):
    _, engine, _, ordinary, api, track, _, _ = setup(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_REVIEW_TOKEN', REVIEW)
    try:
        ordinary.put('/api/v1/agent-reviews/settings', json={'expected_revision': 0, 'track_decisions': 'review'})
        base = f'/api/v1/tracks/{track}'
        context = api.get(base + '/decision-context', headers=auth(READ)).json()
        body = {'decision': 'approved', 'expected_sequence': 0, 'expected_sha256': context['sha256'], 'request_id': str(uuid4())}
        assert api.post(base + '/review', headers=auth(WRITE), json=body).status_code == 200
        url = '/api/v1/agent-reviews/requests/' + body['request_id']
        ordinary.put('/api/v1/agent-reviews/settings', json={'expected_revision': 1, 'track_decisions': 'direct'})
        ordinary.put('/api/v1/agent-reviews/settings', json={'expected_revision': 2, 'track_decisions': 'review'})
        assert ordinary.post(url + '/accept').status_code == 409
        assert ordinary.post(url + '/reject').json()['status'] == 'rejected'
        body['request_id'] = str(uuid4())
        assert api.post(base + '/review', headers=auth(WRITE), json=body).status_code == 200
        url = '/api/v1/agent-reviews/requests/' + body['request_id']
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda action: ordinary.post(url + '/' + action), ['accept', 'reject']))
        assert sorted(r.status_code for r in results) == [200, 409]
        item = ordinary.get(url).json()
        decisions = ordinary.get(base + '/decisions').json()
        assert (item['status'], len(decisions)) in [('accepted', 1), ('rejected', 0)]
    finally:
        engine.dispose()


def test_legacy_creation_set_backup_restores_review_schema(tmp_path, monkeypatch):
    import sqlite3
    database, engine, _, ordinary, _, track, _, _ = setup(tmp_path, monkeypatch)
    engine.dispose()
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('DROP TABLE agent_vst3_recovery_requests');db.execute('DROP TABLE agent_vst3_recovery_policy');db.execute('DROP TABLE agent_vst3_render_requests');db.execute('DROP TABLE agent_vst3_render_policy');db.execute('DROP TABLE agent_vst3_scan_requests');db.execute('DROP TABLE agent_vst3_scan_policy');db.execute('DROP TABLE agent_vst3_setting_requests');db.execute('DROP TABLE agent_visual_delete_requests');db.execute('DROP TABLE agent_visual_delete_policy');db.execute('DROP TABLE agent_visual_imports');db.execute('DROP TABLE agent_music_start_requests');db.execute('DROP TABLE agent_music_start_policy');db.execute('DROP TABLE agent_model_verify_requests');db.execute('DROP TABLE agent_model_selection_requests');db.execute('DROP TABLE agent_model_selection_policy');db.execute('DROP TABLE agent_hls_control_requests');db.execute('DROP TABLE agent_hls_control_policy');db.execute('DROP TABLE agent_local_start_requests')
        db.execute('DROP TABLE idle_player_presence')
        db.execute('DROP TABLE idle_player_epoch')
        db.execute('DROP TABLE agent_local_control_requests')
        db.execute('DROP TABLE agent_local_control_policy')
        db.execute('DROP TABLE local_player_report')
        db.execute('DROP TABLE agent_feed_conflict_requests')
        db.execute('DROP TABLE agent_feed_conflict_policy')
        db.execute('DROP TABLE agent_opml_requests')
        db.execute('DROP TABLE agent_opml_policy')
        db.execute('DROP TABLE agent_feed_delete_requests')
        db.execute('DROP TABLE agent_feed_delete_policy')
        db.execute('DROP TABLE agent_feed_refresh_requests')
        db.execute('DROP TABLE agent_feed_refresh_policy')
        db.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_memory_percent')
        db.execute('ALTER TABLE obs_metric_samples DROP COLUMN gpu_percent')
        db.execute('DROP TABLE agent_prompt_imports')
        db.execute('DROP TABLE agent_feed_rule_requests')
        db.execute('DROP TABLE agent_feed_rule_policy')
        db.execute('DROP TABLE agent_feed_update_requests')
        db.execute('DROP TABLE agent_feed_update_policy')
        db.execute('DROP TRIGGER feed_configuration_version_changed')
        db.execute('DROP TABLE feed_configuration_versions')
        db.execute('DROP TABLE agent_feed_creations')
        db.execute('DROP TABLE agent_alert_settings_requests')
        db.execute('DROP TABLE agent_obs_sync_requests')
        db.execute('DROP TABLE agent_obs_sync_policy')
        db.execute('DROP TABLE agent_scene_control_requests')
        db.execute('DROP TABLE agent_scene_control_policy')
        db.execute('DROP TABLE agent_stream_control_requests')
        db.execute('DROP TABLE agent_stream_control_policy')
        db.execute('DROP TABLE agent_obs_video_requests')
        db.execute('DROP TABLE agent_obs_video_policy')
        db.execute('DROP TABLE agent_lyric_review_requests')
        db.execute('DROP TABLE agent_lyric_review_policy')
        db.execute('DROP TABLE agent_playlist_entry_requests')
        db.execute('DROP TABLE agent_playlist_entry_policy')
        db.execute('DROP TABLE agent_article_requests')
        db.execute('DROP TABLE agent_article_policy')
        db.execute('DROP TABLE agent_prompt_metadata_requests')
        db.execute('DROP TRIGGER prompt_metadata_version_changed')
        db.execute('DROP TABLE prompt_metadata_versions')
        db.execute('DROP TABLE agent_playlist_rule_requests')
        db.execute('DROP TABLE agent_playlist_policy')
        db.execute('DROP TABLE agent_track_reviews')
        db.execute('DROP TABLE agent_review_policy')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0053_creation_sets'")
    archive = tmp_path / 'old.zip'
    create_backup(tmp_path, archive, source_schema='0053_creation_sets')
    restored = tmp_path / 'restored'; restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert ordinary.get('/api/v1/agent-reviews/settings').json() == {'revision': 0, 'track_decisions': 'direct'}
    assert ordinary.get('/api/v1/tracks', params={'artifact_id': track}).json()[0]['id'] == track


def test_user_edit_makes_agent_review_stale(tmp_path, monkeypatch):
    _, engine, _, ordinary, api, track, _, _ = setup(tmp_path, monkeypatch)
    try:
        ordinary.put('/api/v1/agent-reviews/settings', json={'expected_revision': 0, 'track_decisions': 'review'})
        base = f'/api/v1/tracks/{track}'
        context = api.get(base + '/decision-context', headers=auth(READ)).json()
        request_id = str(uuid4())
        body = {'decision': 'approved', 'expected_sequence': 0, 'expected_sha256': context['sha256'], 'request_id': request_id}
        assert api.post(base + '/review', headers=auth(WRITE), json=body).status_code == 200
        assert ordinary.post(base + '/decisions', json={'decision': 'rejected', 'expected_sequence': 0}).status_code == 201
        url = '/api/v1/agent-reviews/requests/' + request_id
        assert ordinary.post(url + '/accept').status_code == 409
        assert ordinary.get(url).json()['status'] == 'pending'
        assert len(ordinary.get(base + '/decisions').json()) == 1
    finally:
        engine.dispose()


def test_direct_request_is_atomic_with_playlist_and_recoverable(tmp_path,monkeypatch):
    _,engine,_,ordinary,api,track,_,_=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_TRACKS_REVIEW_TOKEN',REVIEW)
    try:
        assert ordinary.put('/api/v1/playlist/rules',json={'expected_revision':0,'repeat':False,'skip_invalid':False,'auto_add_approved':True}).status_code==200
        base=f'/api/v1/tracks/{track}';ctx=api.get(base+'/decision-context',headers=auth(READ)).json()
        request={'request_id':str(uuid4()),'decision':'approved','expected_sequence':0,'expected_sha256':ctx['sha256']}
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:api.post(base+'/review',headers=auth(WRITE),json=request),range(2)))
        assert all(r.status_code==200 for r in results),[r.text for r in results]
        receipt=results[0].json();assert receipt==results[1].json() and receipt['status']=='accepted'
        assert receipt['result_sequence']==1 and receipt['playlist_result']=='added'
        assert ordinary.get('/api/v1/agent-reviews/settings').json()=={'revision':1,'track_decisions':'direct'}
        assert len(ordinary.get('/api/v1/playlist').json()['entries'])==1
        assert len(ordinary.get(base+'/decisions').json())==1
        assert api.get('/api/v1/track-reviews/'+request['request_id'],headers=auth(REVIEW)).json()==receipt
        assert api.post(base+'/review',headers=auth(WRITE),json={**request,'decision':'rejected'}).status_code==409
        archive=tmp_path/'direct.zip';create_backup(tmp_path,archive);restored=tmp_path/'restored-direct';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        assert api.get('/api/v1/track-reviews/'+request['request_id'],headers=auth(REVIEW)).json()==receipt
        (restored/'music-artifacts'/f'{track}.wav').unlink()
        assert api.post(base+'/review',headers=auth(WRITE),json=request).json()==receipt
    finally:engine.dispose()


def test_direct_request_respects_later_review_policy(tmp_path,monkeypatch):
    _,engine,_,ordinary,api,track,_,_=setup(tmp_path,monkeypatch)
    try:
        base=f'/api/v1/tracks/{track}';ctx=api.get(base+'/decision-context',headers=auth(READ)).json()
        request={'request_id':str(uuid4()),'decision':'rejected','expected_sequence':0,'expected_sha256':ctx['sha256']}
        result=api.post(base+'/review',headers=auth(WRITE),json=request);assert result.status_code==200 and result.json()['status']=='accepted'
        assert ordinary.put('/api/v1/agent-reviews/settings',json={'expected_revision':1,'track_decisions':'review'}).status_code==200
        assert api.post(base+'/review',headers=auth(WRITE),json=request).json()==result.json()
        next_request={**request,'request_id':str(uuid4()),'expected_sequence':1,'decision':'approved'}
        pending=api.post(base+'/review',headers=auth(WRITE),json=next_request)
        assert pending.status_code==200 and pending.json()['status']=='pending'
        assert len(ordinary.get(base+'/decisions').json())==1
    finally:engine.dispose()


def test_real_mcp_recovers_direct_track_result_after_interruption(tmp_path,monkeypatch):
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
    _,engine,_,ordinary,_,track,_,_=setup(tmp_path,monkeypatch)
    ordinary.put('/api/v1/playlist/rules',json={'expected_revision':0,'repeat':False,'skip_invalid':False,'auto_add_approved':True})
    assert ordinary.put('/api/v1/agent-reviews/settings',json={'expected_revision':0,'track_decisions':'review'}).status_code==200
    backend=Path(__file__).resolve().parents[1]
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    script='''from pathlib import Path
import os,time
from newsrs import agent_review
original=agent_review.propose
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_COMMITTED']).write_text('committed')
 time.sleep(2)
 return result
agent_review.propose=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    flag=tmp_path/'committed';env=os.environ.copy();env.update(NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_TRACKS_TOKEN=READ,
        NEWSRS_AGENT_TRACKS_WRITE_TOKEN=WRITE,NEWSRS_AGENT_TRACKS_REVIEW_TOKEN=REVIEW,NEWSRS_TEST_COMMITTED=str(flag))
    process=subprocess.Popen([sys.executable,'-c',script,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try:
        for _ in range(100):
            if process.poll() is not None:raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/tracks',headers={'Authorization':'Bearer '+READ}),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Test service did not start')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_TRACKS_TOKEN':READ,
                 'NEWSRS_AGENT_TRACKS_WRITE_TOKEN':WRITE,'NEWSRS_AGENT_TRACKS_REVIEW_TOKEN':REVIEW,
                 'NEWSRS_MCP_ALLOWED_SCOPES':'TRACKS,TRACKS_WRITE,TRACKS_REVIEW'})
        async def exercise():
            async with Client(params) as mcp:
                context=(await mcp.call_tool('get_track_decision_context',{'artifact_id':track})).structured_content
                direct={'artifact_id':track,'decision':'approved','expected_sequence':context['sequence'],'expected_sha256':context['sha256']}
                assert (await mcp.call_tool('decide_track',direct)).is_error
                assert (await mcp.call_tool('get_track_decision_context',{'artifact_id':track})).structured_content==context
                review_id=str(uuid4()); review={'artifact_id':track,'request':{**{k:v for k,v in direct.items() if k!='artifact_id'},'request_id':review_id}}
                first=await mcp.call_tool('request_track_review',review)
                assert not first.is_error and first.structured_content['status']=='pending'
                assert (await mcp.call_tool('request_track_review',review)).structured_content==first.structured_content
                assert ordinary.post('/api/v1/agent-reviews/requests/'+review_id+'/reject').status_code==200
                assert ordinary.put('/api/v1/agent-reviews/settings',json={'expected_revision':1,'track_decisions':'direct'}).status_code==200
                flag.unlink(missing_ok=True)
                rid=str(uuid4());args={'artifact_id':track,'request':{'request_id':rid,'decision':'approved',
                    'expected_sequence':context['sequence'],'expected_sha256':context['sha256']}}
                pending=asyncio.create_task(mcp.call_tool('request_track_review',args))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Committed request did not reach delay')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                result=await mcp.call_tool('get_track_review',{'request_id':rid})
                assert not result.is_error and result.structured_content['status']=='accepted' and result.structured_content['playlist_result']=='added'
                repeated=await mcp.call_tool('request_track_review',args)
                assert not repeated.is_error and repeated.structured_content==result.structured_content
        asyncio.run(exercise())
        assert len(ordinary.get('/api/v1/playlist').json()['entries'])==1
        assert len(ordinary.get(f'/api/v1/tracks/{track}/decisions').json())==1
    finally:
        process.terminate();stdout,stderr=process.communicate(timeout=10);engine.dispose()
    assert all(token not in stdout+stderr for token in (READ,WRITE,REVIEW))


def test_review_response_rejects_inconsistent_result():
    import pytest
    from pydantic import ValidationError
    from newsrs.agent_review import ReviewView
    valid={'id':str(uuid4()),'artifact_id':str(uuid4()),'decision':'approved','expected_sequence':0,'expected_sha256':'a'*64,
           'policy_revision':1,'status':'accepted','result_sequence':1,'playlist_result':'added',
           'created_at':'2026-11-11T10:00:00.000000Z','resolved_at':'2026-11-11T10:00:01.000000Z'}
    ReviewView.model_validate(valid)
    for broken in ({'result_sequence':2},{'resolved_at':None},{'playlist_result':'not_applicable'},
                   {'artifact_id':'bad'},{'status':'pending'},{'expected_sha256':'0'},{'policy_revision':0}):
        with pytest.raises(ValidationError):ReviewView.model_validate({**valid,**broken})


def test_policy_change_between_submission_and_transaction_is_enforced(tmp_path,monkeypatch):
    from newsrs import agent_review
    _,engine,_,ordinary,api,track,_,_=setup(tmp_path,monkeypatch)
    try:
        base=f'/api/v1/tracks/{track}';context=api.get(base+'/decision-context',headers=auth(READ)).json()
        original=agent_review._decide_track
        def switch_before_decision(*args,**kwargs):
            result=ordinary.put('/api/v1/agent-reviews/settings',json={'expected_revision':0,'track_decisions':'review'})
            assert result.status_code==200
            return original(*args,**kwargs)
        monkeypatch.setattr(agent_review,'_decide_track',switch_before_decision)
        body={'request_id':str(uuid4()),'decision':'approved','expected_sequence':0,'expected_sha256':context['sha256']}
        result=api.post(base+'/review',headers=auth(WRITE),json=body)
        assert result.status_code==200 and result.json()['status']=='pending'
        assert ordinary.get(base+'/decisions').json()==[]
    finally:engine.dispose()
