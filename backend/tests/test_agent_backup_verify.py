import asyncio
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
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
from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth
from test_agent_backup_catalog import seed, TOKEN

VERIFY = 'F' * 43

def setup(tmp_path, monkeypatch):
    engine, _, api, directory, _ = seed(tmp_path, monkeypatch, 0)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_VERIFY_TOKEN', VERIFY)
    identifier = str(uuid4()); path = directory / (identifier + '.zip')
    create_backup(tmp_path, path)
    context = api.get('/api/v1/backup-verifications/context/'+identifier, headers=auth(TOKEN)).json()
    return engine, api, path, context

def test_verification_idempotence_version_and_restore(tmp_path, monkeypatch):
    engine, api, path, context = setup(tmp_path, monkeypatch)
    data = {'request_id':str(uuid4()), **{key:context[key] for key in ('backup_id','file_version')}}
    try:
        assert api.post('/api/v1/backup-verifications', json=data, headers=auth(TOKEN)).status_code == 403
        assert api.get('/api/v1/backup-verifications/context/'+context['backup_id'], headers=auth(VERIFY)).status_code == 403
        response = api.post('/api/v1/backup-verifications', json=data, headers=auth(VERIFY))
        assert response.status_code == 200, response.text
        value = response.json(); assert value['status']=='verified' and value['sha256']==sha256(path.read_bytes()).hexdigest()
        assert api.get('/api/v1/backup-verifications/'+data['request_id'], headers=auth(TOKEN)).json()==value
        assert api.post('/api/v1/backup-verifications', json=data, headers=auth(VERIFY)).json()==value
        assert api.post('/api/v1/backup-verifications', json={**data,'file_version':'0'*64}, headers=auth(VERIFY)).status_code==409
        path.write_bytes(path.read_bytes()+b'changed')
        changed = api.post('/api/v1/backup-verifications', json={**data,'request_id':str(uuid4())}, headers=auth(VERIFY)).json()
        assert changed['status']=='failed' and changed['sha256'] is None
        # Obtain the new file identity: even a matching identity cannot turn
        # damaged archive contents into a successful test restore.
        path.write_bytes(b'not a valid backup archive')
        corrupt_context = api.get('/api/v1/backup-verifications/context/'+context['backup_id'], headers=auth(TOKEN)).json()
        corrupt = api.post('/api/v1/backup-verifications', json={'request_id':str(uuid4()), 'backup_id':context['backup_id'],
                           'file_version':corrupt_context['file_version']}, headers=auth(VERIFY)).json()
        assert corrupt['status']=='failed' and corrupt['sha256'] is None
        assert not list(path.parent.glob('.newsrs-verify-*'))
    finally: engine.dispose()

def test_concurrent_requests_and_interrupted_restore(tmp_path, monkeypatch):
    from newsrs import agent_backup_verify
    engine, api, path, context = setup(tmp_path, monkeypatch)
    data = {'request_id':str(uuid4()), **{key:context[key] for key in ('backup_id','file_version')}}
    original = agent_backup_verify._verify; started = Event(); resume = Event()
    def delayed(request):
        started.set(); assert resume.wait(15)
        return original(request)
    monkeypatch.setattr(agent_backup_verify, '_verify', delayed)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(api.post,'/api/v1/backup-verifications',json=data,headers=auth(VERIFY))
            assert started.wait(10)
            assert api.post('/api/v1/backup-verifications',json=data,headers=auth(VERIFY)).json()['status']=='running'
            assert api.post('/api/v1/backup-verifications',json={**data,'request_id':str(uuid4())},headers=auth(VERIFY)).status_code==409
            resume.set(); assert future.result(timeout=30).json()['status']=='verified'
        with Session(engine) as session:
            session.execute(text("UPDATE agent_backup_verifications SET status='running',sha256=NULL,finished_at=NULL WHERE id=:id"),{'id':data['request_id']})
            session.commit()
        from newsrs.backup_bundle import create_backup
        snapshot=tmp_path/'with-running.zip'; create_backup(tmp_path,snapshot)
        restore_backup(snapshot,tmp_path/'restored-test')
        with sqlite3.connect(tmp_path/'restored-test'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT status FROM agent_backup_verifications WHERE id=?',(data['request_id'],)).fetchone()==('uncertain',)
    finally: resume.set(); engine.dispose()

def test_archive_mutation_and_busy_lock_do_not_verify(tmp_path, monkeypatch):
    from newsrs import agent_backup_verify, backup_verify_cleanup
    engine, api, path, context = setup(tmp_path, monkeypatch)
    data = {'request_id':str(uuid4()), **{key:context[key] for key in ('backup_id','file_version')}}
    try:
        with backup_verify_cleanup.operation_lock(path.parent):
            result=api.post('/api/v1/backup-verifications',json=data,headers=auth(VERIFY)).json()
            assert result['status']=='failed' and result['sha256'] is None
        original=agent_backup_verify._hash_fd; calls=[]
        def mutate(fd,size):
            result=original(fd,size); calls.append(1)
            if len(calls)==1: path.write_bytes(path.read_bytes()+b'x')
            return result
        monkeypatch.setattr(agent_backup_verify,'_hash_fd',mutate)
        changed=api.post('/api/v1/backup-verifications',json={**data,'request_id':str(uuid4())},headers=auth(VERIFY)).json()
        assert changed['status']=='failed' and changed['sha256'] is None
    finally: engine.dispose()

def test_old_schema_backup_restore(tmp_path, monkeypatch):
    engine, _, _, _ = setup(tmp_path, monkeypatch); engine.dispose()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('DROP TABLE agent_backup_verifications')
        db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0088_agent_backup_create'")
    path=tmp_path/'old88.zip'; create_backup(tmp_path,path,source_schema='0088_agent_backup_create')
    restore_backup(path,tmp_path/'old-restored')
    with sqlite3.connect(tmp_path/'old-restored'/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert db.execute('SELECT count(*) FROM agent_backup_verifications').fetchone()[0]==0

def test_expired_running_receipt_becomes_uncertain(tmp_path, monkeypatch):
    engine, api, _, context = setup(tmp_path, monkeypatch)
    identifier=str(uuid4())
    data={'request_id':identifier,'backup_id':context['backup_id'],'file_version':context['file_version']}
    try:
        with Session(engine) as session:
            session.execute(text("INSERT INTO agent_backup_verifications(id,backup_id,file_version,status,started_at) VALUES(:id,:backup,:version,'running',:stamp)"),
                            {'id':identifier,'backup':context['backup_id'],'version':context['file_version'],'stamp':time.time()-90000})
            session.commit()
        result=api.get('/api/v1/backup-verifications/'+identifier,headers=auth(TOKEN)).json()
        assert result['status']=='uncertain' and result['sha256'] is None
        assert api.post('/api/v1/backup-verifications',json=data,headers=auth(VERIFY)).json()==result
    finally: engine.dispose()

def test_real_stdio_mcp_verifies_archive(tmp_path, monkeypatch):
    engine, _, path, context=setup(tmp_path,monkeypatch)
    with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if service.poll() is not None: raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/backup-catalog',headers=auth(TOKEN)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN':TOKEN,'NEWSRS_AGENT_BACKUP_VERIFY_TOKEN':VERIFY,'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_CATALOG,BACKUP_VERIFY'})
        async def exercise():
            async with Client(params) as mcp:
                view=await mcp.call_tool('get_backup_verify_context',{'backup_id':context['backup_id']})
                assert not view.is_error and view.structured_content==context
                request={'request_id':str(uuid4()),'backup_id':context['backup_id'],'file_version':context['file_version']}
                result=await mcp.call_tool('verify_backup',{'request':request})
                assert not result.is_error and result.structured_content['status']=='verified' and result.structured_content['sha256']==sha256(path.read_bytes()).hexdigest(), result
                check=await mcp.call_tool('get_backup_verification',{'request_id':request['request_id']})
                assert not check.is_error and check.structured_content==result.structured_content
                assert (await mcp.call_tool('verify_backup',{'request':request})).structured_content==result.structured_content
                lost={**request,'request_id':str(uuid4())}; body=json.dumps(lost).encode()
                with socket.create_connection(('127.0.0.1',port),timeout=2) as connection:
                    headers=(f'POST /api/v1/backup-verifications HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                             f'Authorization: Bearer {VERIFY}\r\nContent-Type: application/json\r\n'
                             f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode()
                    connection.sendall(headers+body)
                for _ in range(200):
                    answer=await mcp.call_tool('get_backup_verification',{'request_id':lost['request_id']})
                    if not answer.is_error and answer.structured_content['status']!='running':break
                    await asyncio.sleep(.05)
                assert not answer.is_error and answer.structured_content['status']=='verified'
                assert (await mcp.call_tool('verify_backup',{'request':lost})).structured_content==answer.structured_content
        asyncio.run(exercise())
    finally: service.terminate();service.wait(timeout=10);engine.dispose()
