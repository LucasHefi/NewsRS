"""One-shot cleanup decisions and recovery on disposable backup trees."""
from uuid import uuid4
from sqlalchemy.orm import Session
from fastapi import HTTPException
import pytest
from newsrs import agent_backup_cleanup as core,backup_verify_cleanup as cleanup
from newsrs.backup_bundle import create_backup,restore_backup
from test_agent_backup_catalog import seed

def setup(tmp_path,monkeypatch):
    engine,_,_,root,_=seed(tmp_path,monkeypatch,0)
    folder=root/'.newsrs-verify-12345678';folder.mkdir(mode=0o700);cleanup.mark(folder,'a'*32)
    item=cleanup.list_candidates(root)['items'][0]
    proposal=core.Proposal(request_id=str(uuid4()),name=item['name'],token=item['token'],revision=item['revision'],size_bytes=item['bytes'],expected_policy_revision=0)
    return engine,folder,proposal

def test_review_and_idempotent_completion(tmp_path,monkeypatch):
    engine,folder,p=setup(tmp_path,monkeypatch)
    try:
        with Session(engine) as s:assert core.submit(p,s).status=='pending'
        assert folder.exists()
        with Session(engine) as s:assert core.decide(p.request_id,True,s).status=='completed'
        assert not folder.exists()
        with Session(engine) as s:assert core.submit(p,s).status=='completed'
        with Session(engine) as s:
            with pytest.raises(HTTPException) as error:core.submit(p.model_copy(update={'revision':'b'*64}),s)
            assert error.value.status_code==409
    finally:engine.dispose()

def test_changed_candidate_policy_and_uncertain_do_not_repeat(tmp_path,monkeypatch):
    engine,folder,p=setup(tmp_path,monkeypatch)
    try:
        with Session(engine) as s:assert core.submit(p,s).status=='pending'
        (folder/'new').write_bytes(b'x');(folder/'new').chmod(0o600)
        with Session(engine) as s:
            with pytest.raises(HTTPException):core.decide(p.request_id,True,s)
        with Session(engine) as s:assert core.set_policy('direct',0,s)=={'revision':1,'mode':'direct'}
        with Session(engine) as s:assert core.read(p.request_id,s).status=='rejected'
        item=cleanup.list_candidates(folder.parent)['items'][0]
        q=core.Proposal(request_id=str(uuid4()),name=item['name'],token=item['token'],revision=item['revision'],size_bytes=item['bytes'],expected_policy_revision=1)
        def fail(*args):raise OSError('simulated partial failure')
        monkeypatch.setattr(cleanup,'remove_candidate',fail)
        with Session(engine) as s:assert core.submit(q,s).status=='uncertain'
        with Session(engine) as s:assert core.submit(q,s).status=='uncertain'
        assert folder.exists()
    finally:engine.dispose()

def test_restore_expires_pending_cleanup_requests(tmp_path,monkeypatch):
    engine,folder,p=setup(tmp_path,monkeypatch)
    try:
        with Session(engine) as s:assert core.submit(p,s).status=='pending'
        archive=tmp_path/'backup.zip';create_backup(tmp_path,archive);target=tmp_path/'restored';restore_backup(archive,target)
        from newsrs.db import create_sqlite_engine
        restored=create_sqlite_engine(target/'newsrs.sqlite3')
        try:
            with Session(restored) as s:assert core.read(p.request_id,s).status=='rejected'
        finally:restored.dispose()
        assert folder.exists()
    finally:engine.dispose()

def test_api_scope_and_local_confirmation(tmp_path,monkeypatch):
    from test_agent_audio_api import auth,client
    engine,folder,p=setup(tmp_path,monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CLEANUP_WRITE_TOKEN','c'*43)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CATALOG_TOKEN','B'*43)
    agent=client()
    from newsrs.main import app
    from fastapi.testclient import TestClient
    local=TestClient(app)
    try:
        path='/api/v1/backup-cleanup/requests'
        assert agent.post(path,headers=auth('B'*43),json=p.model_dump()).status_code==403
        response=agent.post(path,headers=auth('c'*43),json=p.model_dump());assert response.status_code==200 and response.json()['status']=='pending'
        assert folder.exists()
        summary=local.get('/api/v1/agent-review-summary').json()
        assert {'kind':'agent-backup-cleanup','count':1} in summary['counts']
        assert agent.get(path+'/'+p.request_id,headers=auth('B'*43)).json()['status']=='pending'
        assert local.get('/api/v1/agent-backup-cleanup/requests').json()[0]['id']==p.request_id
        result=local.post('/api/v1/agent-backup-cleanup/requests/'+p.request_id+'/accept')
        assert result.status_code==200 and result.json()['status']=='completed' and not folder.exists()
        assert all(item['kind']!='agent-backup-cleanup' for item in local.get('/api/v1/agent-review-summary').json()['counts'])
        assert agent.post(path,headers=auth('c'*43),json=p.model_dump()).json()['status']=='completed'
    finally:local.close();agent.close();engine.dispose()

def test_real_mcp_request_and_lost_response_recovery(tmp_path,monkeypatch):
    import asyncio,os,socket,subprocess,sys,time
    from pathlib import Path
    from urllib.error import URLError
    from urllib.request import Request,urlopen
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters
    from test_agent_audio_api import auth
    from fastapi.testclient import TestClient
    from newsrs.main import app
    engine,folder,p=setup(tmp_path,monkeypatch);backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    code='''import os,sys,time
from pathlib import Path
from newsrs import agent_backup_cleanup as core
original=core.submit
def delayed(*args,**kwargs):
 result=original(*args,**kwargs)
 marker=Path(os.environ['NEWSRS_TEST_FLAG'])
 if not marker.exists():marker.write_text('committed');time.sleep(2)
 return result
core.submit=delayed
from newsrs.agent_audio_api import app
import uvicorn
uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[1]),proxy_headers=False,access_log=False)
'''
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_BACKUP_CATALOG_TOKEN='B'*43,NEWSRS_AGENT_BACKUP_CLEANUP_WRITE_TOKEN='c'*43,NEWSRS_TEST_FLAG=str(flag))
    process=subprocess.Popen([sys.executable,'-c',code,str(port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    local=TestClient(app)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/backup-cleanup/policy',headers=auth('B'*43)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN':'B'*43,'NEWSRS_AGENT_BACKUP_CLEANUP_WRITE_TOKEN':'c'*43,'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_CATALOG,BACKUP_CLEANUP_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                pending=asyncio.create_task(mcp.call_tool('request_backup_cleanup',{'data':p.model_dump()}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('No committed request')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                found=await mcp.call_tool('get_backup_cleanup',{'request_id':p.request_id})
                assert not found.is_error and found.structured_content['status']=='pending' and folder.exists()
                response=local.post('/api/v1/agent-backup-cleanup/requests/'+p.request_id+'/accept')
                assert response.status_code==200 and response.json()['status']=='completed' and not folder.exists()
                result=await mcp.call_tool('request_backup_cleanup',{'data':p.model_dump()})
                assert not result.is_error and result.structured_content['status']=='completed'
        asyncio.run(exercise())
    finally:local.close();process.terminate();process.wait(timeout=10);engine.dispose()

def test_migration_0113_and_downgrade_guard(tmp_path,monkeypatch):
    from alembic import command
    from alembic.config import Config
    from pathlib import Path
    from newsrs.migrate import upgrade_database
    import sqlite3
    engine,folder,p=setup(tmp_path,monkeypatch)
    try:
        with Session(engine) as s:core.submit(p,s)
        cfg=Config();cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'newsrs/migrations'))
        with pytest.raises(RuntimeError,match='Cannot discard'):
            with engine.begin() as conn:
                conn.exec_driver_sql('BEGIN IMMEDIATE');cfg.attributes['connection']=conn;command.downgrade(cfg,'0113_agent_prompt_edits')
        with Session(engine) as s:assert core.read(p.request_id,s).status=='pending'
        engine.dispose()
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE IF EXISTS agent_backup_uploads');db.execute('DROP TABLE agent_backup_cleanup_requests');db.execute('DROP TABLE agent_backup_cleanup_policy');db.execute("UPDATE alembic_version SET version_num='0113_agent_prompt_edits'")
        archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0113_agent_prompt_edits');upgrade_database(tmp_path/'newsrs.sqlite3');restore_backup(archive,tmp_path/'restored')
        for path in (tmp_path/'newsrs.sqlite3',tmp_path/'restored'/'newsrs.sqlite3'):
            with sqlite3.connect(path) as db:
                assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images'
                assert db.execute('SELECT count(*) FROM agent_backup_cleanup_requests').fetchone()[0]==0
    finally:engine.dispose()

def test_concurrent_identical_requests_create_one_receipt(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from sqlalchemy import text
    engine,folder,p=setup(tmp_path,monkeypatch)
    try:
        def submit(_):
            with Session(engine) as s:return core.submit(p,s)
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(submit,range(2)))
        assert all(r.status=='pending' for r in results)
        with Session(engine) as s:assert s.execute(text('SELECT count(*) FROM agent_backup_cleanup_requests')).scalar_one()==1
        assert folder.exists()
    finally:engine.dispose()

def test_directory_sync_failure_is_uncertain_and_never_repeated(tmp_path,monkeypatch):
    engine,folder,p=setup(tmp_path,monkeypatch)
    try:
        with Session(engine) as s:assert core.submit(p,s).status=='pending'
        def fail(_fd):raise OSError('synthetic fsync failure')
        monkeypatch.setattr(cleanup.os,'fsync',fail)
        with Session(engine) as s:assert core.decide(p.request_id,True,s).status=='uncertain'
        assert not folder.exists()
        with Session(engine) as s:assert core.submit(p,s).status=='uncertain'
    finally:engine.dispose()

def test_clock_rollback_does_not_corrupt_cleanup_receipt(tmp_path,monkeypatch):
    engine,folder,p=setup(tmp_path,monkeypatch)
    try:
        with Session(engine) as s:pending=core.submit(p,s)
        monkeypatch.setattr(core,'now',lambda:'2000-01-01T00:00:00+00:00')
        with Session(engine) as s:finished=core.decide(p.request_id,True,s)
        assert finished.status=='completed' and not folder.exists()
        assert finished.created_at==pending.created_at and finished.started_at==pending.created_at and finished.resolved_at==pending.created_at
        with Session(engine) as s:assert core.read(p.request_id,s).status=='completed'
        archive=tmp_path/'clock-backup.zip';create_backup(tmp_path,archive)
        restore_backup(archive,tmp_path/'restored-clock')
    finally:engine.dispose()

def test_concurrent_confirmation_does_not_repeat_filesystem_action(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    engine,folder,p=setup(tmp_path,monkeypatch);started=Event();release=Event();calls=[]
    original=cleanup.remove_candidate
    def delayed(*args):
        calls.append(1);started.set()
        assert release.wait(10)
        return original(*args)
    monkeypatch.setattr(cleanup,'remove_candidate',delayed)
    try:
        with Session(engine) as s:assert core.submit(p,s).status=='pending'
        def decide():
            with Session(engine) as s:return core.decide(p.request_id,True,s)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(decide)
            assert started.wait(10)
            second=pool.submit(decide)
            assert second.result(timeout=10).status=='removing'
            assert len(calls)==1 and folder.exists()
            release.set()
            assert first.result(timeout=10).status=='completed'
        assert len(calls)==1 and not folder.exists()
    finally:release.set();engine.dispose()

def test_direct_concurrent_replays_do_not_delete_twice(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    engine,folder,p=setup(tmp_path,monkeypatch);calls=[];original=cleanup.remove_candidate
    def counted(*args):calls.append(1);return original(*args)
    monkeypatch.setattr(cleanup,'remove_candidate',counted)
    try:
        with Session(engine) as s:core.set_policy('direct',0,s)
        p=p.model_copy(update={'expected_policy_revision':1})
        def submit(_):
            with Session(engine) as s:return core.submit(p,s)
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(submit,range(2)))
        assert all(item.status in ('removing','completed') for item in results)
        with Session(engine) as s:assert core.read(p.request_id,s).status=='completed'
        assert calls==[1] and not folder.exists()
    finally:engine.dispose()
