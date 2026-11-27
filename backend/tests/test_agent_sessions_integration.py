import asyncio
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import shutil
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from newsrs import agent_sessions as journal
from newsrs.backup_bundle import create_backup, restore_backup
from newsrs.backup_bundle import BackupError
from newsrs.local_access import AccessControl, _COOKIE
from newsrs.main import app
from newsrs.migrate import upgrade_database
from sqlalchemy.orm import Session
from test_agent_audio_api import auth
from test_agent_model_removal_context import setup

READ, WRITE = 'S'*43, 'T'*43


def test_real_mcp_through_logged_in_ui_and_restore(tmp_path, monkeypatch):
    engine, _, _, old_local, agent = setup(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_SESSION_READ_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_SESSION_REVOKE_TOKEN', WRITE)
    access = AccessControl(b'synthetic', b'synthetic', database=tmp_path/'newsrs.sqlite3')
    first, _ = access.issue(0); second, other = access.issue(0)
    app.state.access_control = access; app.state.access_origin = 'http://newsrs.localhost:18765'
    local = TestClient(app, base_url='http://newsrs.localhost:18765', client=('127.0.0.1',1234))
    headers = {'Cookie':f'{_COOKIE}={first}', 'Origin':'http://newsrs.localhost:18765'}
    with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port = sock.getsockname()[1]
    backend = Path(__file__).resolve().parents[1]; env = os.environ.copy(); env['PYTHONPATH'] = str(backend)
    process = subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],
                               cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if process.poll() is not None: raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/session-requests/policy',headers=auth(READ)),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Agent service unavailable')
        params = StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_SESSION_READ_TOKEN':READ,
                 'NEWSRS_AGENT_SESSION_REVOKE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'SESSION_READ,SESSION_REVOKE'})
        async def scenario():
            async with Client(params) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools} == {'get_session_policy','get_session_request','request_session_observation','request_session_revocation'}
                oid = str(uuid4()); observe = {'request_id':oid,'action':'observe'}
                value = await mcp.call_tool('request_session_observation',{'request':observe})
                assert not value.is_error and value.structured_content['status'] == 'approved'
                assert local.get('/api/v1/agent-sessions/requests?status=approved').status_code == 401
                assert local.post(f'/api/v1/agent-sessions/requests/{oid}/dispatch',headers={**headers,'Origin':'https://evil.example'}).status_code == 403
                assert local.post(f'/api/v1/agent-sessions/requests/{oid}/dispatch',headers=headers).json()['status'] == 'completed'
                view = (await mcp.call_tool('get_session_request',{'request_id':oid})).structured_content
                snapshot = view['result']['snapshot']
                assert first not in str(view) and second not in str(view) and len(snapshot['sessions']) == 2
                rid = str(uuid4()); proposal = {'request_id':rid,'action':'revoke','session_id':other,
                    'instance_id':snapshot['instance_id'],'revision':snapshot['revision']}
                result = await mcp.call_tool('request_session_revocation',{'request':proposal})
                assert not result.is_error and result.structured_content['status'] == 'pending'
                assert local.post(f'/api/v1/agent-sessions/requests/{rid}/dispatch',headers=headers).json()['status'] == 'pending'
                assert local.post(f'/api/v1/agent-sessions/requests/{rid}/accept',headers=headers).json()['status'] == 'approved'
                assert local.post(f'/api/v1/agent-sessions/requests/{rid}/dispatch',headers=headers).json()['result']['revocation'] == 'revoked'
                assert not access.authorized(second)
                assert (await mcp.call_tool('get_session_request',{'request_id':rid})).structured_content['status'] == 'completed'
                assert local.post(f'/api/v1/agent-sessions/requests/{rid}/dispatch',headers=headers).json()['status'] == 'completed'
        asyncio.run(scenario())
        assert agent.post('/api/v1/session-requests/revoke',headers=auth(READ),json={'request_id':str(uuid4()),'action':'observe'}).status_code == 403
        assert agent.get('/api/v1/session-requests/policy',headers=auth(WRITE)).status_code == 403
        archive=tmp_path/'sessions.zip'; create_backup(tmp_path,archive)
        restored=tmp_path/'restored'; restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert db.execute("SELECT status,output_json FROM agent_session_requests WHERE json_extract(input_json,'$.action')='observe'").fetchone() == ('uncertain',None)
            assert db.execute("SELECT status FROM agent_session_requests WHERE json_extract(input_json,'$.action')='revoke'").fetchone() == ('completed',)
    finally:
        process.terminate(); process.wait(timeout=10); local.close(); old_local.close(); agent.close(); engine.dispose()
        del app.state.access_control; del app.state.access_origin


def test_previous_schema_migration_and_restore(tmp_path, monkeypatch):
    engine, _, _, local, agent = setup(tmp_path, monkeypatch)
    local.close(); agent.close(); engine.dispose()
    database = tmp_path/'newsrs.sqlite3'
    with sqlite3.connect(database) as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests'); db.execute('DROP TABLE agent_session_policy')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0093_agent_model_removal'")
    archive = tmp_path/'old.zip'; create_backup(tmp_path,archive,source_schema='0093_agent_model_removal')
    restored=tmp_path/'restored'; restore_backup(archive,restored)
    upgrade_database(database)
    for target in (database,restored/'newsrs.sqlite3'):
        with sqlite3.connect(target) as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone() == ('0125_article_images',)
            assert db.execute('SELECT count(*) FROM agent_session_requests').fetchone() == (0,)


def test_backup_restore_invalidates_inflight_requests_and_rejects_corruption(tmp_path, monkeypatch):
    engine, _, _, local, agent = setup(tmp_path, monkeypatch)
    try:
        pending = journal.Proposal(request_id=str(uuid4()), action='revoke',session_id='a'*32,instance_id='b'*32,revision=1)
        executing = journal.Proposal(request_id=str(uuid4()), action='observe')
        with Session(engine) as session: journal.submit(pending,session)
        with Session(engine) as session: journal.submit(executing,session)
        with Session(engine) as session: assert journal.claim(executing.request_id,session)[1]
        archive=tmp_path/'state.zip'; create_backup(tmp_path,archive)
        restored=tmp_path/'restored-state';restore_backup(archive,restored)
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert dict(db.execute('SELECT id,status FROM agent_session_requests')) == {pending.request_id:'expired',executing.request_id:'uncertain'}
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute("UPDATE agent_session_requests SET dataset_tag='broken' WHERE id=?",(pending.request_id,))
        with pytest.raises(BackupError): create_backup(tmp_path,tmp_path/'invalid.zip')
    finally:
        local.close(); agent.close(); engine.dispose()


@pytest.mark.skipif(os.environ.get('NEWSRS_SESSION_BROWSER_CONFIRM') != '1', reason='Opt-in disposable browser integration')
def test_real_mcp_and_authenticated_browser_revoke_synthetic_session():
    root = Path(__file__).resolve().parents[2]; backend = root/'backend'
    data = Path(tempfile.mkdtemp(prefix='newsrs-session-real-'))
    env = os.environ.copy(); env.update(PYTHONPATH=str(backend), NEWSRS_DATA_DIR=str(data),
        NEWSRS_AGENT_SESSION_READ_TOKEN=READ, NEWSRS_AGENT_SESSION_REVOKE_TOKEN=WRITE)
    server = subprocess.Popen([sys.executable,str(root/'tools/probes/agent_sessions_real_server.py'),'--disposable-test-data',str(data)],
                              cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    agent_process = browser = None
    try:
        for _ in range(300):
            if server.poll() is not None: raise AssertionError('Fixture server stopped: '+server.stderr.read().decode())
            if (data/'fixture.json').exists(): break
            time.sleep(.1)
        else: raise AssertionError('Fixture server unavailable')
        with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
        agent_process = subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],
                                         cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(150):
            if agent_process.poll() is not None: raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/session-requests/policy',headers=auth(READ)),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Agent service unavailable')
        browser = subprocess.Popen(['node',str(root/'tools/probes/agent_sessions_real_browser.cjs'),'--disposable-test-data',str(data),os.environ['NEWSRS_TEST_CHROMIUM']],
                                   cwd=root,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        params = StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_SESSION_READ_TOKEN':READ,
                 'NEWSRS_AGENT_SESSION_REVOKE_TOKEN':WRITE,'NEWSRS_MCP_ALLOWED_SCOPES':'SESSION_READ,SESSION_REVOKE'})
        async def scenario():
            async with Client(params) as mcp:
                for _ in range(300):
                    if browser.poll() is not None: raise AssertionError('Browser stopped: '+browser.stderr.read().decode())
                    if (data/'browser-ready').exists(): break
                    await asyncio.sleep(.1)
                else: raise AssertionError('Browser unavailable')
                oid=str(uuid4()); assert not (await mcp.call_tool('request_session_observation',{'request':{'request_id':oid,'action':'observe'}})).is_error
                for _ in range(120):
                    observed=(await mcp.call_tool('get_session_request',{'request_id':oid})).structured_content
                    if observed['status']=='completed': break
                    await asyncio.sleep(.25)
                else: raise AssertionError('Browser did not relay observation')
                import json
                target=json.loads((data/'fixture.json').read_text())['target']; snap=observed['result']['snapshot']
                rid=str(uuid4()); proposal={'request_id':rid,'action':'revoke','session_id':target,'instance_id':snap['instance_id'],'revision':snap['revision']}
                assert (await mcp.call_tool('request_session_revocation',{'request':proposal})).structured_content['status']=='pending'
                (data/'request-id').write_text(rid)
                for _ in range(160):
                    if browser.poll() is not None and browser.returncode: raise AssertionError('Browser failed: '+browser.stderr.read().decode())
                    result=(await mcp.call_tool('get_session_request',{'request_id':rid})).structured_content
                    if result['status']=='completed': break
                    await asyncio.sleep(.25)
                else: raise AssertionError('Browser did not relay revocation')
                assert result['result']['revocation']=='revoked'
        asyncio.run(scenario())
        assert browser.wait(timeout=20)==0, browser.stderr.read().decode()
    finally:
        for process in (browser,agent_process,server):
            if process is not None and process.poll() is None: process.terminate(); process.wait(timeout=10)
        shutil.rmtree(data)
