import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth, client
from test_vst3_settings import CLASS, SIGNATURE, payload

READ='r'*43
CREATE='c'*43
DELETE='d'*43

@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    for scope,token in [('READ',READ),('CREATE',CREATE),('DELETE',DELETE)]:monkeypatch.setenv('NEWSRS_AGENT_VST3_SETTINGS_'+scope+'_TOKEN',token)
    upgrade_database(tmp_path/'newsrs.sqlite3')
    return TestClient(app,client=('127.0.0.1',1234)),client()

def request(name='Nastavení'):
    return {'request_id':str(uuid4()),'setting':payload(name=name)}

def test_create_delete_and_idempotency(setup):
    ui,agent=setup;proposal=request();base='/api/v1/vst3-setting-requests'
    assert agent.post(base+'/create',json=proposal,headers=auth(READ)).status_code==403
    created=agent.post(base+'/create',json=proposal,headers=auth(CREATE));assert created.status_code==200,created.text
    result=created.json();assert result['operation']=='create'
    assert result['setting']['parameters']==[{'id':1,'value':.25},{'id':42,'value':.75}]
    assert agent.post(base+'/create',json=proposal,headers=auth(CREATE)).json()==result
    changed={**proposal,'setting':{**proposal['setting'],'tail_seconds':3}}
    assert agent.post(base+'/create',json=changed,headers=auth(CREATE)).status_code==409
    assert agent.post(base+'/create',json=request(name='nastavení'),headers=auth(CREATE)).status_code==409
    assert ui.get('/api/v1/vst3/settings',params={'snapshot_signature':SIGNATURE,'class_id':CLASS}).json()['items']==[result['setting']]
    setting_id=result['setting']['id'];ctx=agent.get('/api/v1/vst3-settings/'+setting_id,headers=auth(READ)).json()
    assert ctx['snapshot_sha256']==result['snapshot_sha256']
    deletion={'request_id':str(uuid4()),'setting_id':setting_id,'expected_sha256':'0'*64}
    assert agent.post(base+'/delete',json=deletion,headers=auth(DELETE)).status_code==409
    deletion['expected_sha256']=ctx['snapshot_sha256']
    removed=agent.post(base+'/delete',json=deletion,headers=auth(DELETE));assert removed.status_code==200,removed.text
    assert removed.json()['operation']=='delete' and removed.json()['setting']==result['setting']
    assert agent.post(base+'/delete',json=deletion,headers=auth(DELETE)).json()==removed.json()
    assert agent.get('/api/v1/vst3-settings/'+setting_id,headers=auth(READ)).status_code==404
    assert agent.get(base+'/'+deletion['request_id'],headers=auth(READ)).json()==removed.json()
    assert ui.get('/api/v1/vst3/settings',params={'snapshot_signature':SIGNATURE,'class_id':CLASS}).json()=={'items':[]}

def test_concurrent_create_same_request_and_different_requests(setup):
    _,agent=setup;base='/api/v1/vst3-setting-requests/create';proposal=request()
    def same(_):return client().post(base,json=proposal,headers=auth(CREATE))
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(same,range(2)))
    assert all(r.status_code==200 for r in results) and results[0].json()==results[1].json()
    def other(_):return client().post(base,json=request(name='Další'),headers=auth(CREATE)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(other,range(2)))
    assert sorted(results)==[200,409]

def test_stale_snapshot_is_rejected(setup,tmp_path):
    _,agent=setup;base='/api/v1/vst3-setting-requests';value=agent.post(base+'/create',json=request(),headers=auth(CREATE)).json()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute('UPDATE vst3_parameter_settings SET tail_seconds=3 WHERE id=?',(value['setting']['id'],))
    deletion={'request_id':str(uuid4()),'setting_id':value['setting']['id'],'expected_sha256':value['snapshot_sha256']}
    assert agent.post(base+'/delete',json=deletion,headers=auth(DELETE)).status_code==409
    assert agent.get('/api/v1/vst3-settings/'+value['setting']['id'],headers=auth(READ)).status_code==200

def test_backup_roundtrip_and_rejects_forged_receipt(setup,tmp_path,monkeypatch):
    _,agent=setup;base='/api/v1/vst3-setting-requests';value=agent.post(base+'/create',json=request(),headers=auth(CREATE)).json()
    archive=tmp_path/'backup.zip';backup_bundle.create_backup(tmp_path,archive)
    dest=tmp_path/'restore';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert agent.get(base+'/'+value['id'],headers=auth(READ)).json()==value
    assert agent.get('/api/v1/vst3-settings/'+value['setting']['id'],headers=auth(READ)).json()['snapshot_sha256']==value['snapshot_sha256']
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute("UPDATE agent_vst3_setting_requests SET input_json='{}'")
    with pytest.raises(backup_bundle.BackupError):backup_bundle.create_backup(tmp_path,tmp_path/'bad.zip')

def test_previous_0082_schema_migrates_and_restores(setup,tmp_path,monkeypatch):
    _,agent=setup
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('DROP TABLE agent_vst3_recovery_requests');db.execute('DROP TABLE agent_vst3_recovery_policy');db.execute('DROP TABLE agent_vst3_render_requests');db.execute('DROP TABLE agent_vst3_render_policy');db.execute('DROP TABLE agent_vst3_scan_requests');db.execute('DROP TABLE agent_vst3_scan_policy');db.execute('DROP TABLE agent_vst3_setting_requests');db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0082_agent_visual_delete'")
    archive=tmp_path/'old.zip';backup_bundle.create_backup(tmp_path,archive,source_schema='0082_agent_visual_delete')
    upgrade_database(tmp_path/'newsrs.sqlite3')
    dest=tmp_path/'old-restored';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    with sqlite3.connect(dest/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert db.execute('SELECT count(*) FROM agent_vst3_setting_requests').fetchone()[0]==0

def test_real_stdio_mcp_create_delete(setup):
    ui,agent=setup;proposal=request()
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/vst3-settings?snapshot_signature={SIGNATURE}&class_id={CLASS}',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VST3_SETTINGS_READ_TOKEN':READ,'NEWSRS_AGENT_VST3_SETTINGS_CREATE_TOKEN':CREATE,'NEWSRS_AGENT_VST3_SETTINGS_DELETE_TOKEN':DELETE,'NEWSRS_MCP_ALLOWED_SCOPES':'VST3_SETTINGS_READ,VST3_SETTINGS_CREATE,VST3_SETTINGS_DELETE'})
        async def scenario():
            async with Client(params) as mcp:
                created=await mcp.call_tool('create_vst3_setting',{'data':proposal});assert not created.is_error,created
                item=created.structured_content;setting_id=item['setting']['id']
                context=await mcp.call_tool('get_vst3_setting',{'setting_id':setting_id});assert not context.is_error,context
                deletion={'request_id':str(uuid4()),'setting_id':setting_id,'expected_sha256':context.structured_content['snapshot_sha256']}
                removed=await mcp.call_tool('delete_vst3_setting',{'data':deletion});assert not removed.is_error,removed
                again=await mcp.call_tool('delete_vst3_setting',{'data':deletion});assert again.structured_content==removed.structured_content
                status=await mcp.call_tool('get_vst3_setting_request',{'request_id':deletion['request_id']});assert status.structured_content==removed.structured_content
        asyncio.run(scenario())
    finally:service.terminate();service.wait(timeout=10)


def test_lost_response_after_commit_reconciles_without_repeat(setup,tmp_path):
    from sqlalchemy.orm import Session
    from newsrs import agent_vst3_settings
    from newsrs.db import create_sqlite_engine
    proposal=agent_vst3_settings.Create.model_validate(request())
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    class LostResponseSession(Session):
        def commit(self):
            super().commit()
            raise ConnectionError('simulated lost reply after commit')
    try:
        with LostResponseSession(engine) as session:
            with pytest.raises(ConnectionError):agent_vst3_settings.create(session,proposal)
        with Session(engine) as session:
            result=agent_vst3_settings.get(session,proposal.request_id)
            assert result.operation=='create'
        with Session(engine) as session:
            assert agent_vst3_settings.create(session,proposal)==result
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM vst3_parameter_settings').fetchone()[0]==1
    finally:engine.dispose()


def test_backup_preserves_deleted_setting_history(setup,tmp_path,monkeypatch):
    _,agent=setup;base='/api/v1/vst3-setting-requests'
    created=agent.post(base+'/create',json=request(),headers=auth(CREATE)).json()
    deletion={'request_id':str(uuid4()),'setting_id':created['setting']['id'],'expected_sha256':created['snapshot_sha256']}
    removed=agent.post(base+'/delete',json=deletion,headers=auth(DELETE)).json()
    archive=tmp_path/'deleted.zip';backup_bundle.create_backup(tmp_path,archive)
    destination=tmp_path/'deleted-restored';backup_bundle.restore_backup(archive,destination);monkeypatch.setenv('NEWSRS_DATA_DIR',str(destination))
    assert agent.get(base+'/'+created['id'],headers=auth(READ)).json()==created
    assert agent.get(base+'/'+removed['id'],headers=auth(READ)).json()==removed
    assert agent.get('/api/v1/vst3-settings/'+created['setting']['id'],headers=auth(READ)).status_code==404
    assert agent.post(base+'/delete',json=deletion,headers=auth(DELETE)).json()==removed
