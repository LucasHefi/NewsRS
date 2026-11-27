import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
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
from fastapi import HTTPException
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth, client
from test_visual_media import upload

READ='d'*43
WRITE='e'*43
ASSETS='a'*43

@pytest.fixture
def clients(tmp_path,monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path))
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_DELETE_READ_TOKEN',READ)
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_DELETE_WRITE_TOKEN',WRITE)
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_ASSETS_READ_TOKEN',ASSETS)
    upgrade_database(tmp_path/'newsrs.sqlite3')
    return TestClient(app,client=('127.0.0.1',1234)),client()

def prepare(ui,agent):
    asset=upload(ui).json(); metadata=agent.get('/api/v1/visual-assets/'+asset['id'],headers=auth(ASSETS)).json()
    return {'request_id':str(uuid4()),'asset_id':asset['id'],'expected_policy_revision':0,'expected_sha256':metadata['sha256'],'expected_created_at':metadata['created_at']}

def test_review_idempotency_and_scene_history(clients,tmp_path):
    ui,agent=clients; request=prepare(ui,agent); base='/api/v1/visual-deletes'; identifier=request['request_id']
    assert agent.get(base+'/policy',headers=auth(WRITE)).status_code==403
    assert agent.post(base,json=request,headers=auth(READ)).status_code==403
    pending=agent.post(base,json=request,headers=auth(WRITE)); assert pending.status_code==200 and pending.json()['status']=='pending'
    assert agent.post(base,json=request,headers=auth(WRITE)).json()==pending.json()
    local=ui.get('/api/v1/agent-visual-deletes/requests/'+identifier)
    assert local.status_code==200 and local.json()==pending.json() and local.headers['cache-control']=='private, no-store'
    assert ui.get('/api/v1/agent-visual-deletes/requests/'+str(uuid4())).status_code==404
    assert ui.get('/api/v1/agent-visual-deletes/requests/not-a-uuid').status_code==422
    assert agent.post(base,json={**request,'expected_sha256':'0'*64},headers=auth(WRITE)).status_code==409
    scene=ui.post('/api/v1/visual/scenes',json={'name':'Zprávy','items':[{'asset_id':request['asset_id']}]}).json()
    assert ui.put('/api/v1/visual/scenes/'+scene['id'],json={'name':'Zprávy','items':[],'expected_revision':1}).status_code==200
    assert ui.post('/api/v1/agent-visual-deletes/requests/'+identifier+'/accept').status_code==409
    assert (tmp_path/'visual-assets'/(request['asset_id']+'.bin')).exists()
    assert ui.post('/api/v1/agent-visual-deletes/requests/'+identifier+'/reject').json()['status']=='rejected'

def test_direct_concurrent_and_expected_identity(clients,tmp_path):
    ui,agent=clients; request=prepare(ui,agent); base='/api/v1/visual-deletes'
    assert ui.put('/api/v1/agent-visual-deletes/settings',json={'mode':'direct','expected_revision':0}).status_code==200
    assert agent.post(base,json=request,headers=auth(WRITE)).status_code==409
    request['expected_policy_revision']=1
    wrong={**request,'expected_sha256':'0'*64}
    assert agent.post(base,json=wrong,headers=auth(WRITE)).status_code==409
    def submit(_):return client().post(base,json=request,headers=auth(WRITE))
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(submit,range(2)))
    assert all(r.status_code==200 for r in results)
    result=agent.get(base+'/'+request['request_id'],headers=auth(READ)).json()
    assert result['status']=='completed' and result['file_removed'] and result['directory_synced']
    assert not (tmp_path/'visual-assets'/(request['asset_id']+'.bin')).exists()
    assert agent.post(base,json=request,headers=auth(WRITE)).json()==result

def test_crash_after_database_commit_is_uncertain_and_not_repeated(clients,tmp_path,monkeypatch):
    from newsrs import agent_visual_delete
    ui,agent=clients; request=prepare(ui,agent); base='/api/v1/visual-deletes'; target=base+'/'+request['request_id']
    agent.post(base,json=request,headers=auth(WRITE))
    def fail(_session,_identifier,_asset,directory,_identity):
        os.close(directory); raise HTTPException(409,'simulated lost process')
    monkeypatch.setattr(agent_visual_delete,'_finish',fail)
    assert ui.post('/api/v1/agent-visual-deletes/requests/'+request['request_id']+'/accept').status_code==409
    assert agent.get(target,headers=auth(READ)).json()['status']=='removing'
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('UPDATE agent_visual_delete_requests SET started_at=? WHERE id=?',((datetime.now(timezone.utc)-timedelta(minutes=3)).isoformat(),request['request_id']))
    receipt=agent.get(target,headers=auth(READ)).json()
    assert receipt['status']=='uncertain' and receipt['file_removed'] is None
    assert agent.post(base,json=request,headers=auth(WRITE)).json()==receipt
    assert (tmp_path/'visual-assets'/(request['asset_id']+'.bin')).exists()

def test_restore_rejects_pending_and_marks_removing_uncertain(clients,tmp_path,monkeypatch):
    from newsrs import agent_visual_delete
    ui,agent=clients; pending=prepare(ui,agent); removing=prepare(ui,agent); completed=prepare(ui,agent); base='/api/v1/visual-deletes'
    for item in (pending,removing,completed): assert agent.post(base,json=item,headers=auth(WRITE)).status_code==200
    assert ui.post('/api/v1/agent-visual-deletes/requests/'+completed['request_id']+'/accept').json()['status']=='completed'
    def fail(_session,_identifier,_asset,directory,_identity):os.close(directory);raise HTTPException(409,'interrupted')
    monkeypatch.setattr(agent_visual_delete,'_finish',fail)
    assert ui.post('/api/v1/agent-visual-deletes/requests/'+removing['request_id']+'/accept').status_code==409
    archive=tmp_path/'backup.zip';backup_bundle.create_backup(tmp_path,archive)
    destination=tmp_path/'restored';backup_bundle.restore_backup(archive,destination);monkeypatch.setenv('NEWSRS_DATA_DIR',str(destination))
    assert agent.get(base+'/'+pending['request_id'],headers=auth(READ)).json()['status']=='rejected'
    assert agent.get(base+'/'+removing['request_id'],headers=auth(READ)).json()['status']=='uncertain'
    assert agent.get(base+'/'+completed['request_id'],headers=auth(READ)).json()['status']=='completed'
    assert (destination/'visual-assets'/(pending['asset_id']+'.bin')).exists()

def test_stdio_mcp_request_review_and_result(clients,tmp_path):
    ui,agent=clients; request=prepare(ui,agent)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if service.poll() is not None:raise AssertionError('service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/visual-deletes/policy',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_VISUAL_DELETE_READ_TOKEN':READ,'NEWSRS_AGENT_VISUAL_DELETE_WRITE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'VISUAL_DELETE_READ,VISUAL_DELETE_WRITE'})
        async def scenario():
            async with Client(params) as mcp:
                policy=await mcp.call_tool('get_visual_delete_policy',{});assert policy.structured_content['mode']=='review'
                proposal=await mcp.call_tool('request_visual_delete',{'data':request});assert not proposal.is_error,proposal
                assert proposal.structured_content['status']=='pending'
                accepted=ui.post('/api/v1/agent-visual-deletes/requests/'+request['request_id']+'/accept');assert accepted.status_code==200,accepted.text
                result=await mcp.call_tool('get_visual_delete',{'request_id':request['request_id']});assert result.structured_content['status']=='completed'
                repeat=await mcp.call_tool('request_visual_delete',{'data':request});assert repeat.structured_content==result.structured_content
        asyncio.run(scenario())
    finally:service.terminate();service.wait(timeout=10)


def test_changed_file_and_concurrent_scene_are_not_deleted(clients,tmp_path):
    ui,agent=clients; request=prepare(ui,agent);base='/api/v1/visual-deletes';target='/api/v1/agent-visual-deletes/requests/'+request['request_id']+'/accept'
    agent.post(base,json=request,headers=auth(WRITE)); path=tmp_path/'visual-assets'/(request['asset_id']+'.bin'); data=path.read_bytes()
    path.write_bytes(data[:-1]+bytes([data[-1]^1]))
    assert ui.post(target).status_code==409 and path.exists()
    path.write_bytes(data)
    def scene():return TestClient(app,client=('127.0.0.1',1234)).post('/api/v1/visual/scenes',json={'name':'Souběh','items':[{'asset_id':request['asset_id']}]}).status_code
    def delete():return TestClient(app,client=('127.0.0.1',1234)).post(target).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(scene);b=pool.submit(delete);statuses=(a.result(),b.result())
    assert statuses in ((201,409),(409,200))
    if statuses[0]==201:assert path.exists()


def test_old_0081_migrates_and_restores(clients,tmp_path,monkeypatch):
    ui,agent=clients
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations');db.execute('DROP TABLE agent_vst3_preview_requests');db.execute('DROP TABLE agent_vst3_preview_policy');db.execute('DROP TABLE agent_vst3_recovery_requests');db.execute('DROP TABLE agent_vst3_recovery_policy');db.execute('DROP TABLE agent_vst3_render_requests');db.execute('DROP TABLE agent_vst3_render_policy');db.execute('DROP TABLE agent_vst3_scan_requests');db.execute('DROP TABLE agent_vst3_scan_policy');db.execute('DROP TABLE agent_vst3_setting_requests');db.execute('DROP TABLE agent_visual_delete_requests');db.execute('DROP TABLE agent_visual_delete_policy')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0081_agent_visual_import'")
    archive=tmp_path/'old.zip';backup_bundle.create_backup(tmp_path,archive,source_schema='0081_agent_visual_import')
    upgrade_database(tmp_path/'newsrs.sqlite3')
    assert ui.get('/api/v1/agent-visual-deletes/settings').json()=={'revision':0,'mode':'review'}
    dest=tmp_path/'old-restored';backup_bundle.restore_backup(archive,dest);monkeypatch.setenv('NEWSRS_DATA_DIR',str(dest))
    assert ui.get('/api/v1/agent-visual-deletes/settings').json()=={'revision':0,'mode':'review'}
    with sqlite3.connect(dest/'newsrs.sqlite3') as db:assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'


def test_removed_record_but_unlink_failure_is_reported(clients,tmp_path,monkeypatch):
    from newsrs import agent_visual_delete
    ui,agent=clients;request=prepare(ui,agent);base='/api/v1/visual-deletes';agent.post(base,json=request,headers=auth(WRITE))
    original=agent_visual_delete.os.unlink
    def deny(path,*args,**kwargs):
        if path==request['asset_id']+'.bin':raise PermissionError('simulated failure')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(agent_visual_delete.os,'unlink',deny)
    result=ui.post('/api/v1/agent-visual-deletes/requests/'+request['request_id']+'/accept').json()
    assert result['status']=='completed' and result['file_removed'] is False and result['directory_synced'] is False
    assert agent.post(base,json=request,headers=auth(WRITE)).json()==result
    assert (tmp_path/'visual-assets'/(request['asset_id']+'.bin')).exists()
