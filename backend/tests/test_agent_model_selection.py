from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import sqlite3
from uuid import uuid4
import pytest
from newsrs.backup_bundle import create_backup,restore_backup
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='m'*43
WRITE='n'*43

def setup(tmp_path,monkeypatch):
    db,engine,_,_,ui,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODELS_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_MODELS_WRITE_TOKEN',WRITE)
    monkeypatch.setattr('newsrs.models_api.runtime_for_source',lambda *args:object())
    monkeypatch.setattr('newsrs.models_api.verified_files',lambda _:nullcontext(object()))
    monkeypatch.setattr('newsrs.models_api.verify_unchanged',lambda _:None)
    return db,engine,ui,client()
def payload():return {'request_id':str(uuid4()),'source':'managed','model':'yue2-3b-q8_0','expected_revision':0}

def test_review_atomic_idempotency_and_license(tmp_path,monkeypatch):
    _,engine,ui,api=setup(tmp_path,monkeypatch);data=payload();path='/api/v1/models/source-requests'
    try:
        assert api.post(path,headers=auth(READ),json=data).status_code==403
        assert api.post(path,headers=auth(WRITE),json=data).status_code==409
        assert ui.post('/api/v1/models/acknowledgment',json={'acknowledge':True}).status_code==200
        pending=api.post(path,headers=auth(WRITE),json=data);assert pending.json()['status']=='pending'
        assert api.post(path,headers=auth(WRITE),json={**data,'source':'local_studio'}).status_code==409
        local='/api/v1/agent-model-selection/requests/'+data['request_id']
        response=ui.get(local);assert response.json()==pending.json() and response.headers['cache-control']=='private, no-store'
        assert ui.get('/api/v1/agent-model-selection/requests/'+str(uuid4())).status_code==404
        receipt=ui.post(local+'/accept');assert receipt.status_code==200 and receipt.json()['result_revision']==1
        assert ui.get(local).json()==receipt.json()
        assert api.post(path,headers=auth(WRITE),json=data).json()==receipt.json()
        assert api.get(path+'/'+data['request_id'],headers=auth(READ)).json()==receipt.json()
        assert ui.get('/api/v1/models').json()['selected_source']=='managed'
    finally:engine.dispose()

def test_competing_and_policy_version(tmp_path,monkeypatch):
    _,engine,ui,api=setup(tmp_path,monkeypatch)
    try:
        assert ui.post('/api/v1/models/acknowledgment',json={'acknowledge':True}).status_code==200
        requests=[payload(),payload()]
        for data in requests:assert api.post('/api/v1/models/source-requests',headers=auth(WRITE),json=data).status_code==200
        def accept(data):return ui.post('/api/v1/agent-model-selection/requests/'+data['request_id']+'/accept').status_code
        with ThreadPoolExecutor(max_workers=2) as pool:assert sorted(pool.map(accept,requests))==[200,409]
        stale={'request_id':str(uuid4()),'source':'local_studio','model':'yue2-3b-q8_0','expected_revision':1}
        assert api.post('/api/v1/models/source-requests',headers=auth(WRITE),json=stale).json()['status']=='pending'
        assert ui.put('/api/v1/agent-model-selection/settings',json={'mode':'direct','expected_revision':0}).status_code==200
        assert ui.post('/api/v1/agent-model-selection/requests/'+stale['request_id']+'/accept').status_code==409
        direct={**stale,'request_id':str(uuid4())};receipt=api.post('/api/v1/models/source-requests',headers=auth(WRITE),json=direct)
        assert receipt.json()['status']=='accepted' and receipt.json()['result_revision']==2
    finally:engine.dispose()

def test_backup_restores_pending_as_rejected_and_old_version(tmp_path,monkeypatch):
    db,engine,ui,api=setup(tmp_path,monkeypatch)
    try:
        ui.post('/api/v1/models/acknowledgment',json={'acknowledge':True});data=payload()
        assert api.post('/api/v1/models/source-requests',headers=auth(WRITE),json=data).json()['status']=='pending'
        archive=tmp_path/'new.zip';create_backup(tmp_path,archive);dest=tmp_path/'new';restore_backup(archive,dest)
        with sqlite3.connect(dest/'newsrs.sqlite3') as c:assert c.execute('SELECT status FROM agent_model_selection_requests').fetchone()==('rejected',)
        engine.dispose()
        with sqlite3.connect(db) as c:
            c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('DROP TABLE agent_model_selection_requests');c.execute('DROP TABLE agent_model_selection_policy');c.execute('ALTER TABLE local_player_report DROP COLUMN buffering');c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0077_agent_hls_control'")
        archive2=tmp_path/'old.zip';create_backup(tmp_path,archive2,source_schema='0077_agent_hls_control');dest2=tmp_path/'old';restore_backup(archive2,dest2)
        with sqlite3.connect(dest2/'newsrs.sqlite3') as c:assert c.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
    finally:engine.dispose()

def test_real_mcp_direct_replay_and_result(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,ui,_=setup(tmp_path,monkeypatch)
    assert ui.post('/api/v1/models/acknowledgment',json={'acknowledge':True}).status_code==200
    assert ui.put('/api/v1/agent-model-selection/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    boot="import contextlib; import newsrs.models_api as m; m.runtime_for_source=lambda *a:object(); m.verified_files=lambda _:contextlib.nullcontext(object()); m.verify_unchanged=lambda _:None; import uvicorn; uvicorn.run('newsrs.agent_audio_api:app',host='127.0.0.1',port="+str(port)+",proxy_headers=False)"
    proc=subprocess.Popen([sys.executable,'-c',boot],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if proc.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/models/source-policy',headers=auth(READ)),timeout=2):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_MODELS_READ_TOKEN':READ,'NEWSRS_AGENT_MODELS_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'MODELS_READ,MODELS_WRITE'})
        async def scenario():
            async with Client(params) as mcp:
                data=payload();first=await mcp.call_tool('request_model_source',{'request':data});assert not first.is_error,first
                receipt=first.structured_content;assert receipt['status']=='accepted' and receipt['result_revision']==1
                second=await mcp.call_tool('request_model_source',{'request':data});assert not second.is_error and second.structured_content==receipt
                lookup=await mcp.call_tool('get_model_source_request',{'request_id':data['request_id']});assert not lookup.is_error and lookup.structured_content==receipt
        asyncio.run(scenario())
    finally:proc.terminate();proc.wait(timeout=10);engine.dispose()

def test_policy_changed_during_verification_cannot_apply(tmp_path,monkeypatch):
    import threading
    from contextlib import contextmanager
    _,engine,ui,api=setup(tmp_path,monkeypatch)
    entered=threading.Event();release=threading.Event()
    @contextmanager
    def slow(_):
        entered.set();assert release.wait(10);yield object()
    monkeypatch.setattr('newsrs.models_api.verified_files',slow)
    try:
        ui.post('/api/v1/models/acknowledgment',json={'acknowledge':True});data=payload()
        assert api.post('/api/v1/models/source-requests',headers=auth(WRITE),json=data).json()['status']=='pending'
        path='/api/v1/agent-model-selection/requests/'+data['request_id']+'/accept'
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(ui.post,path);assert entered.wait(10)
            assert ui.put('/api/v1/agent-model-selection/settings',json={'mode':'direct','expected_revision':0}).status_code==200
            release.set();assert future.result(timeout=10).status_code==409
        assert ui.get('/api/v1/models').json()['selected_source']=='local_studio'
        assert api.get('/api/v1/models/source-requests/'+data['request_id'],headers=auth(READ)).json()['status']=='pending'
    finally:release.set();engine.dispose()
