"""Internal work-link validation; no agent deletion endpoint exists yet."""
import os
import asyncio
from pathlib import Path
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from sqlalchemy.orm import Session
from newsrs import agent_music_work_links as links
from newsrs import agent_work_link_cleanup as cleanup
from newsrs.music_lock import quiet_music
from test_job_queue import fixture_queue
from test_playlist import make_track
from newsrs.main import app
from test_agent_audio_api import auth, client

def test_revalidates_and_removes_only_matching_redundant_link(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'cleanup-target')
        final = tmp_path/'music-artifacts'/f'{track}.wav'; final.chmod(0o600)
        other = final.with_name(f'.{track}.{uuid4()}.partial'); os.link(final, other)
        original = final.read_bytes()
        with Session(engine) as session: candidate = links.candidates(session).items[0]
        links.check_or_remove(candidate, False)
        assert other.exists() and final.read_bytes() == original
        before = final.stat(); os.utime(final, ns=(before.st_atime_ns, before.st_mtime_ns+1_000_000))
        with pytest.raises(HTTPException) as changed:
            links.check_or_remove(candidate, True)
        assert changed.value.status_code == 409 and other.exists()
        with Session(engine) as session: current = links.candidates(session).items[0]
        with quiet_music(tmp_path):
            with pytest.raises(HTTPException) as locked: links.check_or_remove(current, True)
            assert locked.value.status_code == 409
        links.check_or_remove(current, True)
        assert not other.exists() and final.read_bytes() == original and final.stat().st_nlink == 1
        with pytest.raises(HTTPException): links.check_or_remove(current, True)
    finally: engine.dispose()

def test_sync_failure_after_unlink_is_not_proof_of_failure(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'cleanup-sync')
        final = tmp_path/'music-artifacts'/f'{track}.wav'; final.chmod(0o600)
        other = final.with_name(f'.{track}.{uuid4()}.partial'); os.link(final, other)
        with Session(engine) as session: candidate = links.candidates(session).items[0]
        monkeypatch.setattr(links.os, 'fsync', lambda _fd: (_ for _ in ()).throw(OSError('synthetic sync failure')))
        with pytest.raises(HTTPException) as error: links.check_or_remove(candidate, True)
        assert error.value.status_code == 409 and not other.exists() and final.exists()
    finally: engine.dispose()

def test_durable_cleanup_requires_approval_and_replays_result(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'durable-cleanup')
        final = tmp_path/'music-artifacts'/f'{track}.wav'; final.chmod(0o600)
        other = final.with_name(f'.{track}.{uuid4()}.partial'); os.link(final, other)
        original=final.read_bytes()
        with Session(engine) as session: candidate=links.candidates(session).items[0]
        proposal=cleanup.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=candidate.job_id,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=0)
        with Session(engine) as session: pending=cleanup.submit(proposal,session)
        assert pending.status=='pending' and other.exists()
        from alembic import command
        from alembic.config import Config
        cfg=Config();cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'newsrs/migrations'))
        with pytest.raises(RuntimeError,match='Cannot discard'):
            with engine.begin() as conn:
                cfg.attributes['connection']=conn;command.downgrade(cfg,'0115_agent_backup_upload')
        with Session(engine) as session: completed=cleanup.decide(pending.id,True,session)
        assert completed.status=='completed' and not other.exists() and final.read_bytes()==original
        with Session(engine) as session: replay=cleanup.submit(proposal,session)
        assert replay==completed
        with Session(engine) as session: assert cleanup.read(pending.id,session)==completed
    finally: engine.dispose()

def test_durable_cleanup_records_uncertain_sync_failure(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track = make_track(tmp_path, queue, spec, 'durable-sync')
        final = tmp_path/'music-artifacts'/f'{track}.wav'; final.chmod(0o600)
        other = final.with_name(f'.{track}.{uuid4()}.partial'); os.link(final, other)
        with Session(engine) as session: candidate=links.candidates(session).items[0]
        proposal=cleanup.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=candidate.job_id,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=0)
        with Session(engine) as session: pending=cleanup.submit(proposal,session)
        monkeypatch.setattr(links.os,'fsync',lambda _fd: (_ for _ in ()).throw(OSError('synthetic')))
        with Session(engine) as session: result=cleanup.decide(pending.id,True,session)
        assert result.status=='uncertain' and not other.exists() and final.exists()
        with Session(engine) as session: assert cleanup.submit(proposal,session)==result
    finally: engine.dispose()

def test_real_mcp_recovers_lost_response_and_local_approval(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    track=make_track(tmp_path,queue,spec,'actual-mcp-cleanup')
    final=tmp_path/'music-artifacts'/f'{track}.wav';final.chmod(0o600);original=final.read_bytes()
    work=final.with_name(f'.{track}.{uuid4()}.partial');os.link(final,work)
    with Session(engine) as session: candidate=links.candidates(session).items[0]
    proposal=cleanup.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=candidate.job_id,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=0)
    backend=Path(__file__).resolve().parents[1];flag=tmp_path/'committed'
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    bootstrap='''import os,sys,time
from pathlib import Path
from newsrs import agent_work_link_cleanup as core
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
    env=os.environ.copy();env.update(PYTHONPATH=str(backend),NEWSRS_DATA_DIR=str(tmp_path),NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN='O'*43,NEWSRS_AGENT_WORK_LINK_CLEANUP_WRITE_TOKEN='W'*43,NEWSRS_TEST_FLAG=str(flag))
    process=subprocess.Popen([sys.executable,'-c',bootstrap,str(port)],cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    local=TestClient(app)
    try:
        for _ in range(150):
            if process.poll() is not None:raise AssertionError('Agent stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/work-link-cleanup/policy',headers=auth('O'*43)),timeout=1):pass
                break
            except URLError:time.sleep(.05)
        else:raise AssertionError('Agent unavailable')
        params=StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN':'O'*43,'NEWSRS_AGENT_WORK_LINK_CLEANUP_WRITE_TOKEN':'W'*43,'NEWSRS_MCP_ALLOWED_SCOPES':'ORPHAN_RESULTS_READ,WORK_LINK_CLEANUP_WRITE'})
        async def exercise():
            async with Client(params) as mcp:
                pending=asyncio.create_task(mcp.call_tool('request_work_link_cleanup',{'data':proposal.model_dump()}))
                for _ in range(100):
                    if flag.exists():break
                    await asyncio.sleep(.05)
                else:raise AssertionError('Request was not committed')
                pending.cancel()
                try:await pending
                except asyncio.CancelledError:pass
                found=await mcp.call_tool('get_work_link_cleanup',{'request_id':proposal.request_id})
                assert not found.is_error and found.structured_content['status']=='pending' and work.exists()
                summary=local.get('/api/v1/agent-review-summary').json()
                assert {'kind':'agent-work-link-cleanup','count':1} in summary['counts']
                accepted=local.post(f'/api/v1/agent-work-link-cleanup/requests/{proposal.request_id}/accept')
                assert accepted.status_code==200 and accepted.json()['status']=='completed'
                repeated=await mcp.call_tool('request_work_link_cleanup',{'data':proposal.model_dump()})
                assert not repeated.is_error and repeated.structured_content['status']=='completed'
        asyncio.run(exercise())
        assert not work.exists() and final.read_bytes()==original
    finally:local.close();process.terminate();process.wait(timeout=10);engine.dispose()

@pytest.mark.parametrize('prior,expected',[('pending','rejected'),('removing','uncertain')])
def test_backup_restores_inflight_request_conservatively(tmp_path, monkeypatch, prior, expected):
    from newsrs.backup_bundle import create_backup, restore_backup
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track=make_track(tmp_path,queue,spec,'backup-work-link')
        final=tmp_path/'music-artifacts'/f'{track}.wav';final.chmod(0o600)
        work=final.with_name(f'.{track}.{uuid4()}.partial');os.link(final,work)
        with Session(engine) as session:candidate=links.candidates(session).items[0]
        proposal=cleanup.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=candidate.job_id,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=0)
        with Session(engine) as session:assert cleanup.submit(proposal,session).status=='pending'
        if prior=='removing':
            from sqlalchemy import text
            with engine.begin() as connection:
                connection.execute(text("UPDATE agent_work_link_cleanup_requests SET status='removing',started_at=created_at WHERE id=:id"),{'id':proposal.request_id})
        archive=tmp_path/'archive.zip';create_backup(tmp_path,archive)
        restored=tmp_path/'restored';restore_backup(archive,restored)
        import sqlite3
        with sqlite3.connect(restored/'newsrs.sqlite3') as db:
            assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0116_agent_work_link_cleanup'
            assert db.execute('SELECT status FROM agent_work_link_cleanup_requests WHERE id=?',(proposal.request_id,)).fetchone()[0]==expected
        assert work.exists() and final.exists()
    finally:engine.dispose()

def test_direct_concurrent_replay_removes_once(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track=make_track(tmp_path,queue,spec,'concurrent-cleanup')
        final=tmp_path/'music-artifacts'/f'{track}.wav';final.chmod(0o600);original=final.read_bytes()
        work=final.with_name(f'.{track}.{uuid4()}.partial');os.link(final,work)
        with Session(engine) as session:candidate=links.candidates(session).items[0]
        with Session(engine) as session: assert cleanup.set_policy('direct',0,session)['revision']==1
        proposal=cleanup.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=candidate.job_id,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=1)
        original_check=links.check_or_remove;calls=[]
        def counted(candidate,remove):
            if remove:calls.append(candidate.id)
            return original_check(candidate,remove)
        monkeypatch.setattr(links,'check_or_remove',counted)
        def submit():
            with Session(engine) as session:return cleanup.submit(proposal,session)
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:submit(),range(2)))
        assert {result.status for result in results} <= {'removing','completed'} and all(result.id==proposal.request_id for result in results)
        with Session(engine) as session: assert cleanup.read(proposal.request_id,session).status=='completed'
        assert calls==[candidate.id] and not work.exists() and final.read_bytes()==original
    finally:engine.dispose()

def test_changed_candidate_and_policy_do_not_remove(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track=make_track(tmp_path,queue,spec,'changed-cleanup')
        final=tmp_path/'music-artifacts'/f'{track}.wav';final.chmod(0o600)
        work=final.with_name(f'.{track}.{uuid4()}.partial');os.link(final,work)
        with Session(engine) as session:candidate=links.candidates(session).items[0]
        proposal=cleanup.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=candidate.job_id,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=0)
        with Session(engine) as session:pending=cleanup.submit(proposal,session)
        with Session(engine) as session:
            with pytest.raises(HTTPException) as conflict:cleanup.submit(proposal.model_copy(update={'revision':'0'*64}),session)
            assert conflict.value.status_code==409
        st=final.stat();os.utime(final,ns=(st.st_atime_ns,st.st_mtime_ns+1_000_000))
        with Session(engine) as session:
            with pytest.raises(HTTPException) as changed:cleanup.decide(pending.id,True,session)
            assert changed.value.status_code==409
        assert work.exists() and final.exists()
        with Session(engine) as session:assert cleanup.set_policy('direct',0,session)['revision']==1
        with Session(engine) as session:assert cleanup.read(pending.id,session).status=='rejected'
        assert work.exists() and final.exists()
    finally:engine.dispose()

def test_clock_rollback_keeps_cleanup_receipt_valid(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        track=make_track(tmp_path,queue,spec,'clock-cleanup')
        final=tmp_path/'music-artifacts'/f'{track}.wav';final.chmod(0o600)
        work=final.with_name(f'.{track}.{uuid4()}.partial');os.link(final,work)
        with Session(engine) as session:candidate=links.candidates(session).items[0]
        proposal=cleanup.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=candidate.job_id,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=0)
        monkeypatch.setattr(cleanup,'now',lambda:'2099-01-01T00:00:00+00:00')
        with Session(engine) as session:pending=cleanup.submit(proposal,session)
        monkeypatch.setattr(cleanup,'now',lambda:'2020-01-01T00:00:00+00:00')
        with Session(engine) as session:result=cleanup.decide(pending.id,True,session)
        assert result.status=='completed' and result.started_at==result.created_at==result.resolved_at
        assert not work.exists() and final.exists()
    finally:engine.dispose()

def test_agent_cleanup_read_and_write_scopes_are_independent(tmp_path, monkeypatch):
    _, engine, queue, spec, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_ORPHAN_RESULTS_READ_TOKEN','O'*43)
    monkeypatch.setenv('NEWSRS_AGENT_WORK_LINK_CLEANUP_WRITE_TOKEN','W'*43)
    api=client()
    try:
        track=make_track(tmp_path,queue,spec,'permission-cleanup')
        final=tmp_path/'music-artifacts'/f'{track}.wav';final.chmod(0o600)
        work=final.with_name(f'.{track}.{uuid4()}.partial');os.link(final,work)
        with Session(engine) as session:candidate=links.candidates(session).items[0]
        proposal=cleanup.Proposal(request_id=str(uuid4()),candidate_id=candidate.id,job_id=candidate.job_id,revision=candidate.revision,size_bytes=candidate.size_bytes,expected_policy_revision=0).model_dump()
        path='/api/v1/work-link-cleanup/requests';policy='/api/v1/work-link-cleanup/policy'
        assert api.get(policy,headers=auth('W'*43)).status_code==403
        assert api.post(path,headers=auth('O'*43),json=proposal).status_code==403
        assert api.post(path,headers={**auth('W'*43),'Origin':'https://example.test'},json=proposal).status_code==403
        response=api.post(path,headers=auth('W'*43),json=proposal)
        assert response.status_code==200 and response.json()['status']=='pending'
        assert api.get(path+'/'+proposal['request_id'],headers=auth('W'*43)).status_code==403
        assert api.get(path+'/'+proposal['request_id'],headers=auth('O'*43)).json()['status']=='pending'
        assert work.exists() and final.exists()
    finally:api.close();engine.dispose()

def test_previous_schema_migrates_and_old_backup_restores(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from newsrs.backup_bundle import create_backup, restore_backup
    from newsrs.migrate import upgrade_database
    import sqlite3
    _, engine, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        cfg=Config();cfg.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'newsrs/migrations'))
        with engine.begin() as conn:
            cfg.attributes['connection']=conn;command.downgrade(cfg,'0115_agent_backup_upload')
        archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0115_agent_backup_upload')
        upgrade_database(tmp_path/'newsrs.sqlite3');restore_backup(archive,tmp_path/'restored-old')
        for database in (tmp_path/'newsrs.sqlite3',tmp_path/'restored-old'/'newsrs.sqlite3'):
            with sqlite3.connect(database) as db:
                assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0116_agent_work_link_cleanup'
                assert db.execute('SELECT count(*) FROM agent_work_link_cleanup_requests').fetchone()[0]==0
    finally:engine.dispose()
