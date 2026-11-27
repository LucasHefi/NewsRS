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
from newsrs.backup_bundle import create_backup, restore_backup
from test_agent_audio_api import auth
from test_agent_backup_catalog import TOKEN
from test_agent_backup_verify import setup, VERIFY

RESTORE = 'G' * 43

def prepare(tmp_path,monkeypatch):
    engine,api,path,context=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_RESTORE_TOKEN',RESTORE)
    proof={'request_id':str(uuid4()),'backup_id':context['backup_id'],'file_version':context['file_version']}
    result=api.post('/api/v1/backup-verifications',json=proof,headers=auth(VERIFY))
    assert result.status_code==200 and result.json()['status']=='verified',result.text
    return engine,api,path,result.json()

def test_restore_proof_scope_no_activation_and_idempotence(tmp_path,monkeypatch):
    engine,api,_,proof=prepare(tmp_path,monkeypatch)
    data={'request_id':str(uuid4()),'verification_id':proof['id']}
    try:
        assert api.post('/api/v1/backup-restores',json=data,headers=auth(TOKEN)).status_code==403
        assert api.post('/api/v1/backup-restores',json={**data,'verification_id':str(uuid4())},headers=auth(RESTORE)).status_code==409
        response=api.post('/api/v1/backup-restores',json=data,headers=auth(RESTORE))
        assert response.status_code==200 and response.json()['status']=='completed',response.text
        result=response.json();dest=tmp_path/'restores'/data['request_id']
        assert (dest/'newsrs.sqlite3').is_file()
        assert not (tmp_path/'.newsrs-dataset-selection.json').exists()
        with sqlite3.connect(dest/'newsrs.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM articles').fetchone()[0]>0
        assert api.get('/api/v1/backup-restores/'+data['request_id'],headers=auth(TOKEN)).json()==result
        assert api.post('/api/v1/backup-restores',json=data,headers=auth(RESTORE)).json()==result
        assert api.post('/api/v1/backup-restores',json={**data,'verification_id':str(uuid4())},headers=auth(RESTORE)).status_code==409
    finally:engine.dispose()

def test_modified_archive_and_existing_destination_are_never_overwritten(tmp_path,monkeypatch):
    engine,api,path,proof=prepare(tmp_path,monkeypatch)
    try:
        identifier=str(uuid4());root=tmp_path/'restores';root.mkdir(mode=0o700);dest=root/identifier;dest.mkdir(mode=0o700)
        marker=dest/'keep';marker.write_bytes(b'keep')
        data={'request_id':identifier,'verification_id':proof['id']}
        assert api.post('/api/v1/backup-restores',json=data,headers=auth(RESTORE)).json()['status']=='uncertain'
        assert marker.read_bytes()==b'keep'
        path.write_bytes(path.read_bytes()+b'change')
        other={'request_id':str(uuid4()),'verification_id':proof['id']}
        result=api.post('/api/v1/backup-restores',json=other,headers=auth(RESTORE)).json()
        assert result['status']=='uncertain' and not (tmp_path/'restores'/other['request_id']).exists()
        assert api.post('/api/v1/backup-restores',json=other,headers=auth(RESTORE)).json()==result
    finally:engine.dispose()

def test_concurrency_and_restored_running_receipt(tmp_path,monkeypatch):
    from newsrs import agent_backup_restore
    engine,api,_,proof=prepare(tmp_path,monkeypatch)
    data={'request_id':str(uuid4()),'verification_id':proof['id']};started=Event();resume=Event()
    original=agent_backup_restore._restore
    def delayed(receipt):started.set();assert_wait=resume.wait(15);assert assert_wait;return original(receipt)
    monkeypatch.setattr(agent_backup_restore,'_restore',delayed)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(api.post,'/api/v1/backup-restores',json=data,headers=auth(RESTORE))
            assert started.wait(10)
            assert api.post('/api/v1/backup-restores',json=data,headers=auth(RESTORE)).json()['status']=='running'
            assert api.post('/api/v1/backup-restores',json={**data,'request_id':str(uuid4())},headers=auth(RESTORE)).status_code==409
            resume.set();assert future.result(timeout=30).json()['status']=='completed'
        with Session(engine) as session:
            session.execute(text("UPDATE agent_backup_restores SET status='running',finished_at=NULL WHERE id=:id"),{'id':data['request_id']});session.commit()
        snapshot=tmp_path/'with-running-restore.zip';create_backup(tmp_path,snapshot)
        restore_backup(snapshot,tmp_path/'test-restored')
        with sqlite3.connect(tmp_path/'test-restored'/'newsrs.sqlite3') as db:
            assert db.execute('SELECT status FROM agent_backup_restores WHERE id=?',(data['request_id'],)).fetchone()==('uncertain',)
    finally:resume.set();engine.dispose()

def test_change_during_restore_is_not_published(tmp_path,monkeypatch):
    from newsrs import agent_backup_verify
    engine,api,path,proof=prepare(tmp_path,monkeypatch)
    original=agent_backup_verify._hash_fd;calls=[]
    def mutate(fd,size):
        value=original(fd,size);calls.append(1)
        if len(calls)==2:path.write_bytes(path.read_bytes()+b'changed')
        return value
    monkeypatch.setattr(agent_backup_verify,'_hash_fd',mutate)
    data={'request_id':str(uuid4()),'verification_id':proof['id']}
    try:
        result=api.post('/api/v1/backup-restores',json=data,headers=auth(RESTORE)).json()
        assert len(calls)==2 and result['status']=='uncertain'
        assert not (tmp_path/'restores'/data['request_id']).exists()
        assert not list(path.parent.glob('.newsrs-verify-*'))
    finally:engine.dispose()

def test_interruption_after_publication_preserves_dataset_without_replay(tmp_path,monkeypatch):
    from newsrs import backup_bundle
    engine,api,_,proof=prepare(tmp_path,monkeypatch)
    original=backup_bundle._fsync_directory
    def fail_after_publication(path):
        if path==tmp_path/'restores':raise OSError('synthetic sync error')
        return original(path)
    monkeypatch.setattr(backup_bundle,'_fsync_directory',fail_after_publication)
    data={'request_id':str(uuid4()),'verification_id':proof['id']}
    try:
        result=api.post('/api/v1/backup-restores',json=data,headers=auth(RESTORE)).json()
        assert result['status']=='uncertain' and (tmp_path/'restores'/data['request_id']/'newsrs.sqlite3').is_file()
        assert api.post('/api/v1/backup-restores',json=data,headers=auth(RESTORE)).json()==result
    finally:engine.dispose()

def test_previous_schema_restores_new_table(tmp_path,monkeypatch):
    engine,_,_,_=prepare(tmp_path,monkeypatch);engine.dispose()
    with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
        db.execute('DROP TABLE agent_obs_scene_create_requests');db.execute('DROP TABLE agent_obs_scene_create_policy');db.execute('DROP TABLE agent_obs_vst_dialog_policy');db.execute('DROP TABLE agent_obs_vst_requests');db.execute('DROP TABLE agent_obs_vst_policy');db.execute('DROP TABLE agent_job_cancellations');db.execute('DROP TABLE agent_prompt_creations');db.execute('DROP TABLE agent_stream_edit_receipts');db.execute('DROP TABLE agent_lyric_edit_receipts');db.execute('DROP TABLE agent_scene_library_requests');db.execute('DROP TABLE agent_scene_library_policy');db.execute('DROP TABLE agent_library_creations');db.execute('DROP TABLE creation_set_imports');db.execute('DROP TABLE agent_vst3_live_check_requests');db.execute('DROP TABLE agent_vst3_live_check_policy');db.execute('DROP TABLE agent_vst3_snapshot_delete_requests');db.execute('DROP TABLE agent_vst3_snapshot_delete_policy');db.execute('DROP TABLE agent_engine_import_requests');db.execute('DROP TABLE agent_engine_import_policy');db.execute('DROP TABLE agent_model_partial_discard_requests');db.execute('DROP TABLE agent_model_partial_discard_policy');db.execute('DROP TABLE agent_manual_transfer_cancel_requests');db.execute('DROP TABLE agent_manual_transfer_cancel_policy');db.execute('DROP TABLE agent_provider_change_requests');db.execute('DROP TABLE agent_provider_change_policy');db.execute('DROP TABLE agent_session_requests');db.execute('DROP TABLE agent_session_policy');db.execute('DROP TABLE agent_model_removal_requests');db.execute('DROP TABLE agent_model_removal_policy');db.execute('DROP TABLE agent_visual_control_requests');db.execute('DROP TABLE agent_visual_control_policy');db.execute('DROP TABLE agent_model_license_requests');db.execute('DROP TABLE agent_backup_restores');db.execute('ALTER TABLE local_player_report DROP COLUMN buffering');db.execute('DROP TABLE IF EXISTS agent_style_edit_receipts');db.execute('DROP TABLE IF EXISTS agent_set_edit_receipts');db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_backup_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_prompt_edit_receipts');db.execute("UPDATE alembic_version SET version_num='0089_agent_backup_verify'")
    old=tmp_path/'old89.zip';create_backup(tmp_path,old,source_schema='0089_agent_backup_verify')
    restore_backup(old,tmp_path/'restored-old')
    with sqlite3.connect(tmp_path/'restored-old'/'newsrs.sqlite3') as db:
        assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
        assert db.execute('SELECT count(*) FROM agent_backup_restores').fetchone()[0]==0

def test_real_stdio_mcp_and_lost_response(tmp_path,monkeypatch):
    engine,_,_,proof=prepare(tmp_path,monkeypatch)
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    backend=Path(__file__).resolve().parents[1];env=os.environ.copy();env['PYTHONPATH']=str(backend)
    service=subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if service.poll() is not None:raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/backup-catalog',headers=auth(TOKEN)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent service unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN':TOKEN,'NEWSRS_AGENT_BACKUP_RESTORE_TOKEN':RESTORE,'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_CATALOG,BACKUP_RESTORE'})
        async def exercise():
            async with Client(params) as mcp:
                request={'request_id':str(uuid4()),'verification_id':proof['id']}
                result=await mcp.call_tool('restore_backup',{'request':request})
                assert not result.is_error and result.structured_content['status']=='completed',result
                assert (await mcp.call_tool('get_backup_restore',{'request_id':request['request_id']})).structured_content==result.structured_content
                assert (tmp_path/'restores'/request['request_id']/'newsrs.sqlite3').is_file()
                lost={**request,'request_id':str(uuid4())};body=json.dumps(lost).encode()
                with socket.create_connection(('127.0.0.1',port),timeout=2) as connection:
                    headers=(f'POST /api/v1/backup-restores HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {RESTORE}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n').encode()
                    connection.sendall(headers+body)
                for _ in range(200):
                    found=await mcp.call_tool('get_backup_restore',{'request_id':lost['request_id']})
                    if not found.is_error and found.structured_content['status']!='running':break
                    await asyncio.sleep(.05)
                assert not found.is_error and found.structured_content['status']=='completed'
                assert (await mcp.call_tool('restore_backup',{'request':lost})).structured_content==found.structured_content
        asyncio.run(exercise())
    finally:service.terminate();service.wait(timeout=10);engine.dispose()
