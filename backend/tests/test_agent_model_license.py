import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request,urlopen
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from newsrs import agent_model_license as license_requests
from newsrs.backup_bundle import create_backup,restore_backup
from newsrs.main import app
from test_agent_audio_api import auth,client
from test_job_queue import fixture_queue

READ='N'*43
WRITE='O'*43

def setup(tmp_path,monkeypatch):
    _,engine,_,_,_,*_=fixture_queue(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODELS_READ_TOKEN',READ);monkeypatch.setenv('NEWSRS_AGENT_MODELS_LICENSE_REQUEST_TOKEN',WRITE)
    ui=TestClient(app,base_url='http://127.0.0.1:18765',client=('127.0.0.1',1234))
    return engine,ui,client()

@pytest.mark.parametrize('family',['yue2','acestep'])
def test_request_needs_explicit_local_user_acknowledgment(tmp_path,monkeypatch,family):
    engine,ui,api=setup(tmp_path,monkeypatch);terms=license_requests.terms(family)
    data={'request_id':str(uuid4()),'model_family':family,'expected_revision':terms['revision']}
    try:
        assert api.post('/api/v1/models/license-requests',headers=auth(READ),json=data).status_code==403
        response=api.post('/api/v1/models/license-requests',headers=auth(WRITE),json=data)
        assert response.status_code==200 and response.json()['status']=='pending'
        assert response.json()['license_url']==terms['license_url']
        assert api.post('/api/v1/models/license-requests',headers=auth(WRITE),json=data).json()==response.json()
        assert api.post('/api/v1/models/license-requests',headers=auth(WRITE),json={**data,'expected_revision':'0'*40}).status_code==409
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:assert db.execute('SELECT count(*) FROM model_license_acknowledgments').fetchone()[0]==0
        endpoint='/api/v1/agent-model-license/requests/'+data['request_id']+'/accept'
        assert ui.post(endpoint,json={'acknowledged':False}).status_code==422
        assert ui.post(endpoint,json={'acknowledged':1}).status_code==422
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:assert db.execute('SELECT count(*) FROM model_license_acknowledgments').fetchone()[0]==0
        accepted=ui.post(endpoint,json={'acknowledged':True});assert accepted.status_code==200 and accepted.json()['status']=='completed'
        assert ui.post(endpoint,json={'acknowledged':True}).json()==accepted.json()
        assert api.get('/api/v1/models/license-requests/'+data['request_id'],headers=auth(READ)).json()==accepted.json()
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:assert db.execute('SELECT count(*) FROM model_license_acknowledgments').fetchone()[0]==1
        archive=tmp_path/'completed-license.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'completed-restored')
        with sqlite3.connect(tmp_path/'completed-restored'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT status,acknowledgment_id FROM agent_model_license_requests WHERE id=?',(data['request_id'],)).fetchone()==('completed',accepted.json()['acknowledgment_id'])
    finally:ui.close();engine.dispose()

def test_concurrency_rejection_and_restored_pending(tmp_path,monkeypatch):
    engine,ui,api=setup(tmp_path,monkeypatch);terms=license_requests.terms('yue2')
    data={'request_id':str(uuid4()),'model_family':'yue2','expected_revision':terms['revision']}
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:api.post('/api/v1/models/license-requests',headers=auth(WRITE),json=data),range(2)))
        assert all(x.status_code==200 and x.json()['status']=='pending' for x in results)
        archive=tmp_path/'license-test.zip';create_backup(tmp_path,archive);restore_backup(archive,tmp_path/'restored')
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT status FROM agent_model_license_requests WHERE id=?',(data['request_id'],)).fetchone()==('rejected',)
        rejected=ui.post('/api/v1/agent-model-license/requests/'+data['request_id']+'/reject');assert rejected.json()['status']=='rejected'
        assert ui.post('/api/v1/agent-model-license/requests/'+data['request_id']+'/accept',json={'acknowledged':True}).status_code==409
    finally:ui.close();engine.dispose()

def test_previous_schema_restore(tmp_path,monkeypatch):
    engine,ui,_=setup(tmp_path,monkeypatch);ui.close();engine.dispose()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0090_agent_backup_restore'")
    archive=tmp_path/'old90.zip';create_backup(tmp_path,archive,source_schema='0090_agent_backup_restore');restore_backup(archive,tmp_path/'old-restored')
    with sqlite3.connect(tmp_path/'old-restored'/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert db.execute('SELECT count(*) FROM agent_model_license_requests').fetchone()[0]==0

def test_real_stdio_mcp_cannot_acknowledge_and_can_find_result(tmp_path,monkeypatch):
    engine,ui,_=setup(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if service.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/models/runtime',headers=auth(READ)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        options=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_MODELS_READ_TOKEN':READ,'NEWSRS_AGENT_MODELS_LICENSE_REQUEST_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'MODELS_READ,MODELS_LICENSE_REQUEST'})
        async def scenario():
            async with Client(options) as mcp:
                terms=license_requests.terms('yue2');data={'request_id':str(uuid4()),'model_family':'yue2','expected_revision':terms['revision']}
                names={tool.name for tool in (await mcp.list_tools()).tools};assert 'request_model_license_acknowledgment' in names and 'get_model_license_request' in names and 'accept_model_license' not in names
                result=await mcp.call_tool('request_model_license_acknowledgment',{'request':data})
                assert not result.is_error and result.structured_content['status']=='pending'
                assert (await mcp.call_tool('accept_model_license',{'request_id':data['request_id']})).is_error
                accepted=ui.post('/api/v1/agent-model-license/requests/'+data['request_id']+'/accept',json={'acknowledged':True})
                assert accepted.status_code==200 and accepted.json()['status']=='completed'
                found=await mcp.call_tool('get_model_license_request',{'request_id':data['request_id']})
                assert not found.is_error and found.structured_content==accepted.json()
                assert (await mcp.call_tool('request_model_license_acknowledgment',{'request':data})).structured_content==found.structured_content
                other={'request_id':str(uuid4()),'model_family':'acestep','expected_revision':license_requests.terms('acestep')['revision']}
                body=json.dumps(other).encode()
                with socket.create_connection(('127.0.0.1',port),timeout=2) as connection:
                    headers=(f'POST /api/v1/models/license-requests HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {WRITE}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode()
                    connection.sendall(headers+body)
                for _ in range(200):
                    lost=await mcp.call_tool('get_model_license_request',{'request_id':other['request_id']})
                    if not lost.is_error:break
                    await asyncio.sleep(.05)
                assert not lost.is_error and lost.structured_content['status']=='pending'
                assert (await mcp.call_tool('request_model_license_acknowledgment',{'request':other})).structured_content==lost.structured_content
        asyncio.run(scenario())
    finally:service.terminate();service.wait(timeout=10);ui.close();engine.dispose()
