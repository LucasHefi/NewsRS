from concurrent.futures import ThreadPoolExecutor
import sqlite3,threading,time
from uuid import uuid4
import pytest
from newsrs.backup_bundle import create_backup,restore_backup
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue
from test_yue_worker import runtime_fixture

READ='m'*43
VERIFY='v'*43
OTHER='j'*43

def setup(tmp_path,monkeypatch):
    db,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    runtime=runtime_fixture(tmp_path)
    monkeypatch.setenv('NEWSRS_AGENT_MODELS_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_MODELS_VERIFY_TOKEN',VERIFY);monkeypatch.setenv('NEWSRS_AGENT_JOBS_TOKEN',OTHER)
    monkeypatch.setattr('newsrs.models_api.runtime_for_source',lambda *args:runtime)
    return db,engine,runtime,client()
def request():return {'request_id':str(uuid4()),'source':'managed','model':'yue2-3b-q8_0'}

def test_real_hashing_scopes_idempotency_and_changed_file(tmp_path,monkeypatch):
    _,engine,runtime,api=setup(tmp_path,monkeypatch);data=request();path='/api/v1/models/verify-requests'
    try:
        assert api.post(path,headers=auth(READ),json=data).status_code==403
        result=api.post(path,headers=auth(VERIFY),json=data);assert result.status_code==200 and result.json()['status']=='verified'
        assert str(tmp_path) not in result.text and VERIFY not in result.text
        runtime.model.write_bytes(b'tampered')
        assert api.post(path,headers=auth(VERIFY),json=data).json()==result.json()
        assert api.get(path+'/'+data['request_id'],headers=auth(READ)).json()==result.json()
        assert api.post(path,headers=auth(VERIFY),json={**data,'source':'local_studio'}).status_code==409
        assert api.post(path,headers=auth(VERIFY),json=request()).json()['status']=='failed'
    finally:engine.dispose()

def test_concurrent_request_and_interrupted_result(tmp_path,monkeypatch):
    from contextlib import contextmanager
    from newsrs.yue_worker import verified_files
    _,engine,runtime,api=setup(tmp_path,monkeypatch);data=request();path='/api/v1/models/verify-requests';entered=threading.Event();release=threading.Event()
    @contextmanager
    def slow(runtime):
        entered.set();assert release.wait(10)
        with verified_files(runtime) as files:yield files
    monkeypatch.setattr('newsrs.models_api.verified_files',slow)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(api.post,path,headers=auth(VERIFY),json=data);assert entered.wait(10)
            assert api.get(path+'/'+data['request_id'],headers=auth(READ)).json()['status']=='running'
            assert api.post(path,headers=auth(VERIFY),json=data).json()['status']=='running'
            assert api.post(path,headers=auth(VERIFY),json=request()).status_code==409
            release.set();assert future.result(timeout=10).json()['status']=='verified'
    finally:release.set();engine.dispose()

def test_restore_marks_prior_checks_uncertain_and_upgrades_old(tmp_path,monkeypatch):
    db,engine,runtime,api=setup(tmp_path,monkeypatch);path='/api/v1/models/verify-requests'
    try:
        assert api.post(path,headers=auth(VERIFY),json=request()).json()['status']=='verified'
        archive=tmp_path/'new.zip';create_backup(tmp_path,archive);dest=tmp_path/'restored';restore_backup(archive,dest)
        with sqlite3.connect(dest/'newsrs.sqlite3') as c:assert c.execute('SELECT status FROM agent_model_verify_requests').fetchone()==('uncertain',)
        engine.dispose()
        with sqlite3.connect(db) as c:
            c.execute('DROP TABLE agent_obs_scene_create_requests');c.execute('DROP TABLE agent_obs_scene_create_policy');c.execute('DROP TABLE agent_obs_vst_dialog_policy');c.execute('DROP TABLE agent_obs_vst_requests');c.execute('DROP TABLE agent_obs_vst_policy');c.execute('DROP TABLE agent_job_cancellations');c.execute('DROP TABLE agent_prompt_creations');c.execute('DROP TABLE agent_stream_edit_receipts');c.execute('DROP TABLE agent_lyric_edit_receipts');c.execute('DROP TABLE agent_scene_library_requests');c.execute('DROP TABLE agent_scene_library_policy');c.execute('DROP TABLE agent_library_creations');c.execute('DROP TABLE creation_set_imports');c.execute('DROP TABLE agent_vst3_live_check_requests');c.execute('DROP TABLE agent_vst3_live_check_policy');c.execute('DROP TABLE agent_vst3_snapshot_delete_requests');c.execute('DROP TABLE agent_vst3_snapshot_delete_policy');c.execute('DROP TABLE agent_engine_import_requests');c.execute('DROP TABLE agent_engine_import_policy');c.execute('DROP TABLE agent_model_partial_discard_requests');c.execute('DROP TABLE agent_model_partial_discard_policy');c.execute('DROP TABLE agent_manual_transfer_cancel_requests');c.execute('DROP TABLE agent_manual_transfer_cancel_policy');c.execute('DROP TABLE agent_provider_change_requests');c.execute('DROP TABLE agent_provider_change_policy');c.execute('DROP TABLE agent_session_requests');c.execute('DROP TABLE agent_session_policy');c.execute('DROP TABLE agent_model_removal_requests');c.execute('DROP TABLE agent_model_removal_policy');c.execute('DROP TABLE agent_visual_control_requests');c.execute('DROP TABLE agent_visual_control_policy');c.execute('DROP TABLE agent_model_license_requests');c.execute('DROP TABLE agent_backup_restores');c.execute('DROP TABLE agent_backup_verifications');c.execute('DROP TABLE agent_backup_creations');c.execute('DROP TABLE agent_vst3_preview_requests');c.execute('DROP TABLE agent_vst3_preview_policy');c.execute('DROP TABLE agent_vst3_recovery_requests');c.execute('DROP TABLE agent_vst3_recovery_policy');c.execute('DROP TABLE agent_vst3_render_requests');c.execute('DROP TABLE agent_vst3_render_policy');c.execute('DROP TABLE agent_vst3_scan_requests');c.execute('DROP TABLE agent_vst3_scan_policy');c.execute('DROP TABLE agent_vst3_setting_requests');c.execute('DROP TABLE agent_visual_delete_requests');c.execute('DROP TABLE agent_visual_delete_policy');c.execute('DROP TABLE agent_visual_imports');c.execute('DROP TABLE agent_music_start_requests');c.execute('DROP TABLE agent_music_start_policy');c.execute('DROP TABLE agent_model_verify_requests');c.execute('ALTER TABLE local_player_report DROP COLUMN buffering');c.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');c.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');c.execute('DROP TABLE IF EXISTS song_wizard_runs');c.execute('DROP TABLE IF EXISTS local_lyric_receipts');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_backup_uploads');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');c.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');c.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');c.execute("UPDATE alembic_version SET version_num='0078_agent_model_selection'")
        old=tmp_path/'old.zip';create_backup(tmp_path,old,source_schema='0078_agent_model_selection');dest2=tmp_path/'old';restore_backup(old,dest2)
        with sqlite3.connect(dest2/'newsrs.sqlite3') as c:assert c.execute('SELECT version_num FROM alembic_version').fetchone()==('0125_article_images',)
    finally:engine.dispose()

def test_real_mcp_file_verification(tmp_path,monkeypatch):
    import asyncio,json,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    _,engine,runtime,_=setup(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    values={'engine':str(runtime.engine_dir),'model':str(runtime.model),'vae':str(runtime.vae),'hashes':runtime.hashes}
    env['NEWSRS_TEST_SYNTHETIC_RUNTIME']=json.dumps(values)
    boot="import os,json; from pathlib import Path; from newsrs.yue_worker import YueRuntime; import newsrs.models_api as m; d=json.loads(os.environ['NEWSRS_TEST_SYNTHETIC_RUNTIME']); rt=YueRuntime(Path(d['engine']),Path(d['model']),Path(d['vae']),d['hashes']); m.runtime_for_source=lambda *a:rt; import uvicorn; uvicorn.run('newsrs.agent_audio_api:app',host='127.0.0.1',port="+str(port)+",proxy_headers=False)"
    process=subprocess.Popen([sys.executable,'-c',boot],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/models/source-policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_MODELS_READ_TOKEN':READ,'NEWSRS_AGENT_MODELS_VERIFY_TOKEN':VERIFY,'NEWSRS_MCP_ALLOWED_SCOPES':'MODELS_READ,MODELS_VERIFY'})
        async def scenario():
            async with Client(params) as mcp:
                data=request();result=await mcp.call_tool('verify_music_model',{'request':data});assert not result.is_error,result
                receipt=result.structured_content;assert receipt['status']=='verified'
                again=await mcp.call_tool('verify_music_model',{'request':data});assert not again.is_error and again.structured_content==receipt
                read=await mcp.call_tool('get_model_verification',{'request_id':data['request_id']});assert not read.is_error and read.structured_content==receipt
        asyncio.run(scenario())
    finally:process.terminate();process.wait(timeout=10);engine.dispose()

def test_check_timeout_and_revision_provenance(tmp_path,monkeypatch):
    from newsrs import agent_model_verify
    db,engine,runtime,api=setup(tmp_path,monkeypatch);path='/api/v1/models/verify-requests';data=request()
    try:
        original=api.post(path,headers=auth(VERIFY),json=data).json();assert original['status']=='verified'
        monkeypatch.setattr(agent_model_verify,'REVISION','f'*40);monkeypatch.setattr(agent_model_verify,'ENGINE_REVISION','e'*40)
        again=api.get(path+'/'+data['request_id'],headers=auth(READ)).json()
        assert again['model_revision']==original['model_revision'] and again['engine_revision']==original['engine_revision']
        other=request();now=time.time()
        with sqlite3.connect(db) as c:
            c.execute("INSERT INTO agent_model_verify_requests(id,source,model,model_revision,engine_revision,status,started_at) VALUES(?,?,?,?,?,'running',?)",(other['request_id'],other['source'],other['model'],'f'*40,'e'*40,now-1801))
        assert api.get(path+'/'+other['request_id'],headers=auth(READ)).json()['status']=='uncertain'
        assert api.post(path,headers=auth(VERIFY),json=other).json()['status']=='uncertain'
    finally:engine.dispose()
