import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from threading import Event
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from mcp import Client
from mcp.client.stdio import StdioServerParameters
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.backup_bundle import restore_backup
from test_agent_audio_api import auth
from test_agent_backup_catalog import seed, TOKEN

CREATE = 'E' * 43


def test_creation_is_durable_idempotent_and_restores_interrupted_receipt(tmp_path, monkeypatch):
    engine, _, api, directory, _ = seed(tmp_path, monkeypatch, 0)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CREATE_TOKEN', CREATE)
    identifier = str(uuid4())
    try:
        assert api.post('/api/v1/backup-creations', json={'request_id':identifier}, headers=auth(TOKEN)).status_code == 403
        result = api.post('/api/v1/backup-creations', json={'request_id':identifier}, headers=auth(CREATE))
        assert result.status_code == 200, result.text
        assert result.json()['status'] == 'completed' and result.json()['id'] == identifier
        path = directory / (identifier + '.zip'); assert path.is_file()
        saved = path.read_bytes()
        assert api.post('/api/v1/backup-creations', json={'request_id':identifier}, headers=auth(CREATE)).json() == result.json()
        assert path.read_bytes() == saved
        assert api.get('/api/v1/backup-creations/'+identifier, headers=auth(CREATE)).status_code == 403
        assert api.get('/api/v1/backup-creations/'+identifier, headers=auth(TOKEN)).json() == result.json()
        restore_backup(path, tmp_path/'restored')
        with sqlite3.connect(tmp_path/'restored'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT status FROM agent_backup_creations WHERE id=?',(identifier,)).fetchone() == ('uncertain',)
    finally:
        engine.dispose()


def test_concurrency_duplicate_and_interrupted_result(tmp_path, monkeypatch):
    from newsrs import backup_bundle
    engine, _, api, directory, _ = seed(tmp_path, monkeypatch, 0)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CREATE_TOKEN', CREATE)
    started = Event(); resume = Event(); original = backup_bundle.create_backup
    def delayed(*args, **kwargs):
        started.set(); assert resume.wait(10)
        return original(*args, **kwargs)
    monkeypatch.setattr(backup_bundle, 'create_backup', delayed)
    identifier = str(uuid4())
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            request = pool.submit(api.post, '/api/v1/backup-creations', json={'request_id':identifier}, headers=auth(CREATE))
            assert started.wait(10)
            repeated = api.post('/api/v1/backup-creations', json={'request_id':identifier}, headers=auth(CREATE))
            assert repeated.status_code == 200 and repeated.json()['status'] == 'running'
            assert api.post('/api/v1/backup-creations', json={'request_id':str(uuid4())}, headers=auth(CREATE)).status_code == 409
            resume.set(); assert request.result(timeout=30).json()['status'] == 'completed'
        other = str(uuid4())
        def failed(*args, **kwargs): raise OSError('sensitive path')
        monkeypatch.setattr(backup_bundle, 'create_backup', failed)
        failed_result = api.post('/api/v1/backup-creations', json={'request_id':other}, headers=auth(CREATE))
        assert failed_result.json()['status'] == 'uncertain' and 'sensitive' not in failed_result.text
        monkeypatch.setattr(backup_bundle, 'create_backup', lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('must not repeat')))
        assert api.post('/api/v1/backup-creations', json={'request_id':other}, headers=auth(CREATE)).json() == failed_result.json()
        assert not (directory/(other+'.zip')).exists()
    finally:
        resume.set(); engine.dispose()


def test_timeout_marks_uncertain_without_replaying(tmp_path, monkeypatch):
    engine, _, api, _, _ = seed(tmp_path, monkeypatch, 0)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CREATE_TOKEN', CREATE)
    identifier = str(uuid4())
    try:
        with Session(engine) as session:
            session.execute(text("INSERT INTO agent_backup_creations(id,status,started_at) VALUES(:id,'running',:stamp)"), {'id':identifier,'stamp':time.time()-90000})
            session.commit()
        first = api.get('/api/v1/backup-creations/'+identifier, headers=auth(TOKEN)).json()
        assert first['status'] == 'uncertain' and first['finished_at'] is not None
        assert api.post('/api/v1/backup-creations', json={'request_id':identifier}, headers=auth(CREATE)).json() == first
    finally:
        engine.dispose()


def test_previous_schema_archive_upgrades_on_restore(tmp_path, monkeypatch):
    from newsrs.backup_bundle import create_backup
    engine, _, _, _, _ = seed(tmp_path, monkeypatch, 0)
    engine.dispose()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications');db.execute('DROP TABLE agent_backup_creations')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0087_agent_vst3_preview'")
    archive=tmp_path/'old.zip'
    create_backup(tmp_path, archive, source_schema='0087_agent_vst3_preview')
    restore_backup(archive, tmp_path/'restored-old')
    with sqlite3.connect(tmp_path/'restored-old'/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert db.execute('SELECT count(*) FROM agent_backup_creations').fetchone()[0]==0


def test_real_stdio_mcp_creation_and_lookup(tmp_path, monkeypatch):
    engine, _, _, directory, _ = seed(tmp_path, monkeypatch, 0)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CREATE_TOKEN', CREATE)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    backend = Path(__file__).resolve().parents[1]; env=os.environ.copy(); env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if service.poll() is not None: raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/backup-catalog',headers=auth(TOKEN)),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={
            'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN':TOKEN,
            'NEWSRS_AGENT_BACKUP_CREATE_TOKEN':CREATE,'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_CATALOG,BACKUP_CREATE'})
        identifier=str(uuid4())
        async def exercise():
            async with Client(params) as mcp:
                names={x.name for x in (await mcp.list_tools()).tools}
                assert names == {'get_backup_upload_evidence', 'list_backup_uploads','get_backup_upload','create_backup','get_backup_creation','list_backup_catalog','list_backup_verification_leftovers','get_backup_cleanup_policy','get_backup_cleanup','list_restored_datasets','get_backup_verify_context','get_backup_verification','get_backup_restore'}
                created=await mcp.call_tool('create_backup',{'request_id':identifier})
                assert not created.is_error and created.structured_content['status']=='completed', created
                result=await mcp.call_tool('get_backup_creation',{'request_id':identifier})
                assert not result.is_error and result.structured_content==created.structured_content
                assert (await mcp.call_tool('create_backup',{'request_id':identifier})).structured_content==created.structured_content
                # Send another request then abandon the HTTP connection before
                # reading any response. The same identity remains observable.
                lost_id = str(uuid4()); body = json.dumps({'request_id':lost_id}).encode()
                with socket.create_connection(('127.0.0.1', port), timeout=2) as connection:
                    headers=(f'POST /api/v1/backup-creations HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                             f'Authorization: Bearer {CREATE}\r\nContent-Type: application/json\r\n'
                             f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode()
                    connection.sendall(headers + body)
                for _ in range(200):
                    lost = await mcp.call_tool('get_backup_creation', {'request_id':lost_id})
                    if not lost.is_error and lost.structured_content['status'] != 'running': break
                    await asyncio.sleep(.05)
                assert not lost.is_error and lost.structured_content['status'] == 'completed'
                retried = await mcp.call_tool('create_backup', {'request_id':lost_id})
                assert not retried.is_error and retried.structured_content == lost.structured_content
                assert (directory/(lost_id+'.zip')).is_file()
        asyncio.run(exercise())
        assert (directory/(identifier+'.zip')).is_file()
    finally:
        service.terminate(); service.wait(timeout=10); engine.dispose()
