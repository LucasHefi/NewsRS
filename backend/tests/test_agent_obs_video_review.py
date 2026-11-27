from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

from newsrs import agent_obs_video
from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth
from test_agent_obs_video import PREVIEW, WRITE, prepare, preview, apply
from test_obs_video_apply import FakeVideoObs

BASE='/api/v1/obs-video-reviews'
USER='/api/v1/agent-obs-video-reviews'

def test_review_requires_user_and_replays_receipt_after_backup(tmp_path,monkeypatch):
    with FakeVideoObs() as obs:
        engine,ordinary,profile,api=prepare(tmp_path,monkeypatch,obs)
        try:
            assert ordinary.put(USER+'/settings',json={'mode':'review','expected_revision':0}).status_code==200
            ticket=preview(api,profile).json()['ticket']; data={'request_id':str(uuid4()),'ticket':ticket}
            assert api.post(BASE,headers=auth(PREVIEW),json=data).status_code==403
            first=api.post(BASE,headers=auth(WRITE),json=data)
            assert first.status_code==200, first.text
            assert first.json()['status']=='pending' and ticket not in first.text
            assert api.post(BASE,headers=auth(WRITE),json=data).json()==first.json()
            assert apply(api,ticket).status_code==409
            assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).status_code==409
            assert 'SetVideoSettings' not in obs.requests
            approved=ordinary.post(USER+'/requests/'+data['request_id']+'/accept')
            assert approved.status_code==200 and approved.json()['status']=='approved'
            recovered=ordinary.get(USER+'/requests/'+data['request_id'])
            assert recovered.status_code==200 and recovered.json()==approved.json()
            assert recovered.headers['cache-control']=='private, no-store'
            assert ordinary.get(USER+'/requests/not-a-uuid').status_code==422
            assert ordinary.get(USER+'/requests/'+str(uuid4())).status_code==404
            result=api.post(BASE+'/execute',headers=auth(WRITE),json=data)
            assert result.status_code==200, result.text
            assert result.json()['status']=='completed' and result.json()['result']['outcome']=='applied'
            assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).json()==result.json()
            assert api.get(BASE+'/'+data['request_id'],headers=auth(PREVIEW)).json()==result.json()
            assert obs.requests.count('SetVideoSettings')==1
            archive=tmp_path/'obs-video.zip';create_backup(tmp_path,archive)
            restored=tmp_path/'restore';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
            assert api.get(BASE+'/'+data['request_id'],headers=auth(PREVIEW)).json()==result.json()
        finally:engine.dispose()

def test_concurrent_execute_and_stale_policy_or_obs_state(tmp_path,monkeypatch):
    with FakeVideoObs() as obs:
        engine,ordinary,profile,api=prepare(tmp_path,monkeypatch,obs)
        try:
            settings=USER+'/settings'
            ordinary.put(settings,json={'mode':'review','expected_revision':0})
            ticket=preview(api,profile).json()['ticket']; data={'request_id':str(uuid4()),'ticket':ticket}
            assert api.post(BASE,headers=auth(WRITE),json=data).status_code==200
            ordinary.put(settings,json={'mode':'direct','expected_revision':1})
            ordinary.put(settings,json={'mode':'review','expected_revision':2})
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==409
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/reject').status_code==200
            ticket=preview(api,profile).json()['ticket']; data={'request_id':str(uuid4()),'ticket':ticket}
            assert api.post(BASE,headers=auth(WRITE),json=data).status_code==200
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses=list(pool.map(lambda _:api.post(BASE+'/execute',headers=auth(WRITE),json=data),range(2)))
            assert all(r.status_code==200 for r in responses)
            assert {r.json()['status'] for r in responses} <= {'running','completed'}
            assert obs.requests.count('SetVideoSettings')==1
            ticket=preview(api,profile).json()['ticket']; data={'request_id':str(uuid4()),'ticket':ticket}
            assert api.post(BASE,headers=auth(WRITE),json=data).status_code==200
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
            obs.record=True
            result=api.post(BASE+'/execute',headers=auth(WRITE),json=data)
            assert result.json()['status']=='completed' and result.json()['result']['outcome']=='output_active'
            assert obs.requests.count('SetVideoSettings')==1
        finally:engine.dispose()

def test_unknown_result_never_replays(tmp_path,monkeypatch):
    with FakeVideoObs(disconnect=True) as obs:
        engine,ordinary,profile,api=prepare(tmp_path,monkeypatch,obs)
        try:
            ticket=preview(api,profile).json()['ticket'];data={'request_id':str(uuid4()),'ticket':ticket}
            assert api.post(BASE,headers=auth(WRITE),json=data).json()['status']=='approved'
            result=api.post(BASE+'/execute',headers=auth(WRITE),json=data)
            assert result.status_code==200 and result.json()['result']['outcome']=='uncertain'
            assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).json()==result.json()
            assert obs.requests.count('SetVideoSettings')==1
        finally:engine.dispose()

def test_old_backup_and_expired_preview(tmp_path,monkeypatch):
    with FakeVideoObs() as obs:
        engine,ordinary,profile,api=prepare(tmp_path,monkeypatch,obs)
        try:
            now=[1000.0];monkeypatch.setattr(agent_obs_video,'_now',lambda:now[0])
            ticket=preview(api,profile).json()['ticket'];now[0]+=60
            assert api.post(BASE,headers=auth(WRITE),json={'request_id':str(uuid4()),'ticket':ticket}).status_code==409
        finally:engine.dispose()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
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
        db.execute('DROP TABLE agent_obs_video_requests');db.execute('DROP TABLE agent_obs_video_policy')
        db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0059_agent_lyric_review'")
    archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0059_agent_lyric_review')
    restored=tmp_path/'restored';restore_backup(archive,restored);monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
    assert ordinary.get(USER+'/settings').json()=={'mode':'direct','revision':0}

def test_real_stdio_mcp_approved_request_and_recovery(tmp_path,monkeypatch):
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
    with FakeVideoObs() as obs:
        engine,ordinary,profile,_=prepare(tmp_path,monkeypatch,obs)
        assert ordinary.put(USER+'/settings',json={'mode':'review','expected_revision':0}).status_code==200
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
        service=subprocess.Popen([sys.executable,'-m','newsrs.agent_audio_api','--port',str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if service.poll() is not None: raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs-video-reviews/policy',headers=auth(PREVIEW)),timeout=1): pass
                    break
                except URLError: time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            options={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN':PREVIEW,
                     'NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_VIDEO_PREVIEW,OBS_VIDEO_WRITE'}
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],env=options,cwd=backend)
            async def exercise():
                async with Client(params) as mcp:
                    listed={t.name for t in (await mcp.list_tools()).tools}
                    assert {'preview_stream_profile_apply','apply_stream_profile','request_obs_video_apply','execute_obs_video_request','get_obs_video_review','get_obs_video_review_policy'} <= listed
                    assert (await mcp.call_tool('get_obs_video_review_policy',{})).structured_content['mode']=='review'
                    p=await mcp.call_tool('preview_stream_profile_apply',{'profile_id':profile['id'],'expected_revision':1})
                    assert not p.is_error
                    ticket=p.structured_content['ticket'];rid=str(uuid4());data={'request':{'request_id':rid,'ticket':ticket}}
                    r=await mcp.call_tool('request_obs_video_apply',data)
                    assert not r.is_error and r.structured_content['status']=='pending' and ticket not in str(r.content)
                    assert (await mcp.call_tool('execute_obs_video_request',data)).is_error
                    assert (await mcp.call_tool('apply_stream_profile',{'ticket':ticket,'confirmed':True})).is_error
                    assert ordinary.post(USER+'/requests/'+rid+'/accept').status_code==200
                    completed=await mcp.call_tool('execute_obs_video_request',data)
                    assert not completed.is_error and completed.structured_content['status']=='completed'
                    assert completed.structured_content['result']['outcome']=='applied'
                    assert (await mcp.call_tool('get_obs_video_review',{'request_id':rid})).structured_content==completed.structured_content
                    assert (await mcp.call_tool('execute_obs_video_request',data)).structured_content==completed.structured_content
                    assert obs.requests.count('SetVideoSettings')==1
            asyncio.run(exercise())
        finally:
            service.terminate();stdout,stderr=service.communicate(timeout=10);engine.dispose()
        assert PREVIEW not in stdout+stderr and WRITE not in stdout+stderr and 'test-password' not in stdout+stderr

def test_legacy_apply_and_policy_change_are_serialized(tmp_path,monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    with FakeVideoObs() as obs:
        engine,ordinary,profile,api=prepare(tmp_path,monkeypatch,obs)
        try:
            original=agent_obs_video.apply
            started=threading.Event();release=threading.Event()
            async def wait_inside(*args,**kwargs):
                started.set()
                assert release.wait(5)
                return await original(*args,**kwargs)
            monkeypatch.setattr(agent_obs_video,'apply',wait_inside)
            ticket=preview(api,profile).json()['ticket']
            with ThreadPoolExecutor(max_workers=2) as pool:
                applying=pool.submit(apply,api,ticket)
                assert started.wait(5)
                change=pool.submit(ordinary.put,USER+'/settings',json={'mode':'review','expected_revision':0})
                assert not change.done()
                release.set()
                assert applying.result(timeout=10).status_code==200
                assert change.result(timeout=10).status_code==200
            assert obs.requests.count('SetVideoSettings')==1
        finally:engine.dispose()

def test_mcp_recovers_interrupted_response_after_obs_write(tmp_path,monkeypatch):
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
    with FakeVideoObs() as obs:
        engine,ordinary,profile,_=prepare(tmp_path,monkeypatch,obs)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        backend=Path(__file__).resolve().parents[1];flag=tmp_path/'obs-written'
        bootstrap='''import asyncio,os
from pathlib import Path
from newsrs import agent_obs_video
original=agent_obs_video.apply
async def delayed(*args,**kwargs):
 result=await original(*args,**kwargs)
 Path(os.environ['NEWSRS_TEST_OBS_WRITTEN']).write_text('done')
 await asyncio.sleep(2)
 return result
agent_obs_video.apply=delayed
from newsrs.agent_audio_api import app
import sys,uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
        env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_TEST_OBS_WRITTEN=str(flag))
        service=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            for _ in range(100):
                if service.poll() is not None:raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs-video-reviews/policy',headers=auth(PREVIEW)),timeout=1):pass
                    break
                except URLError:time.sleep(.05)
            else:raise AssertionError('Agent service did not start')
            params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
                'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN':PREVIEW,
                'NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'OBS_VIDEO_PREVIEW,OBS_VIDEO_WRITE'})
            async def exercise():
                async with Client(params) as mcp:
                    p=await mcp.call_tool('preview_stream_profile_apply',{'profile_id':profile['id'],'expected_revision':1})
                    rid=str(uuid4());data={'request':{'request_id':rid,'ticket':p.structured_content['ticket']}}
                    assert (await mcp.call_tool('request_obs_video_apply',data)).structured_content['status']=='approved'
                    pending=asyncio.create_task(mcp.call_tool('execute_obs_video_request',data))
                    for _ in range(100):
                        if flag.exists():break
                        await asyncio.sleep(.05)
                    else:raise AssertionError('OBS write did not occur')
                    pending.cancel()
                    try:await pending
                    except asyncio.CancelledError:pass
                    observed=await mcp.call_tool('get_obs_video_review',{'request_id':rid})
                    assert not observed.is_error and observed.structured_content['status'] in ('running','completed','uncertain')
                    repeated=await mcp.call_tool('execute_obs_video_request',data)
                    assert not repeated.is_error and repeated.structured_content['status'] in ('running','completed','uncertain')
                    for _ in range(100):
                        observed=await mcp.call_tool('get_obs_video_review',{'request_id':rid})
                        if observed.structured_content['status']!='running':break
                        await asyncio.sleep(.05)
                    assert observed.structured_content['status'] in ('completed','uncertain')
                    assert obs.requests.count('SetVideoSettings')==1
            asyncio.run(exercise())
        finally:
            service.terminate();stdout,stderr=service.communicate(timeout=10);engine.dispose()
        assert PREVIEW not in stdout+stderr and WRITE not in stdout+stderr and 'test-password' not in stdout+stderr

def test_interrupted_running_request_becomes_uncertain_and_never_replays(tmp_path,monkeypatch):
    from datetime import datetime,timedelta,timezone
    from newsrs.alert_history import timestamp
    with FakeVideoObs() as obs:
        engine,_,profile,api=prepare(tmp_path,monkeypatch,obs)
        try:
            ticket=preview(api,profile).json()['ticket'];data={'request_id':str(uuid4()),'ticket':ticket}
            assert api.post(BASE,headers=auth(WRITE),json=data).status_code==200
            old=timestamp((datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat())
            with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
                db.execute("UPDATE agent_obs_video_requests SET status='running',started_at=? WHERE id=?",(old,data['request_id']))
            result=api.get(BASE+'/'+data['request_id'],headers=auth(PREVIEW))
            assert result.status_code==200 and result.json()['status']=='uncertain'
            assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).json()==result.json()
            assert 'SetVideoSettings' not in obs.requests
            create_backup(tmp_path,tmp_path/'uncertain.zip')
        finally:engine.dispose()

def test_persisted_preview_tampering_cannot_authorize_other_change(tmp_path,monkeypatch):
    import json
    with FakeVideoObs() as obs:
        engine,ordinary,profile,api=prepare(tmp_path,monkeypatch,obs)
        try:
            ordinary.put(USER+'/settings',json={'mode':'review','expected_revision':0})
            ticket=preview(api,profile).json()['ticket'];data={'request_id':str(uuid4()),'ticket':ticket}
            assert api.post(BASE,headers=auth(WRITE),json=data).status_code==200
            with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
                row=db.execute('SELECT target_json FROM agent_obs_video_requests WHERE id=?',(data['request_id'],)).fetchone()
                target=json.loads(row[0]);target['width']=1280
                db.execute('UPDATE agent_obs_video_requests SET target_json=? WHERE id=?',(json.dumps(target),data['request_id']))
            assert ordinary.post(USER+'/requests/'+data['request_id']+'/accept').status_code==200
            assert api.post(BASE+'/execute',headers=auth(WRITE),json=data).status_code==409
            assert 'SetVideoSettings' not in obs.requests
        finally:engine.dispose()
