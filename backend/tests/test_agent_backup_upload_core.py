"""Core state machine for a future resumable agent backup upload."""
import base64
from hashlib import sha256
from uuid import uuid4
from sqlalchemy.orm import Session
from fastapi import HTTPException
import pytest
from newsrs import agent_backup_upload as upload
from test_agent_backup_catalog import seed

def setup(tmp_path,monkeypatch):
    engine,_,_,root,_=seed(tmp_path,monkeypatch,0)
    return engine,root

def part(offset,data):return upload.Part(offset=offset,base64=base64.b64encode(data).decode(),sha256=sha256(data).hexdigest())

def test_resume_replay_complete_and_no_overwrite(tmp_path,monkeypatch):
    engine,root=setup(tmp_path,monkeypatch);data=b'PK synthetic backup content';p=upload.Proposal(id=str(uuid4()),size_bytes=len(data),sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:assert upload.begin(s,p).status=='receiving'
        with Session(engine) as s:assert upload.put(s,p.id,part(0,data[:5])).received_bytes==5
        with Session(engine) as s:assert upload.put(s,p.id,part(0,data[:5])).received_bytes==5
        with Session(engine) as s:
            with pytest.raises(HTTPException):upload.put(s,p.id,part(0,b'xxxxx'))
        with Session(engine) as s:assert upload.put(s,p.id,part(5,data[5:])).received_bytes==len(data)
        with Session(engine) as s:assert upload.complete(s,p.id).status=='completed'
        assert (root/(p.id+'.zip')).read_bytes()==data
        with Session(engine) as s:assert upload.complete(s,p.id).status=='completed'
        with Session(engine) as s:
            with pytest.raises(HTTPException):upload.begin(s,p.model_copy(update={'sha256':'0'*64}))
    finally:engine.dispose()

def test_cancel_and_uncertain_publication_are_not_replayed(tmp_path,monkeypatch):
    engine,root=setup(tmp_path,monkeypatch);data=b'PK data';p=upload.Proposal(id=str(uuid4()),size_bytes=len(data),sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:upload.begin(s,p);upload.put(s,p.id,part(0,data))
        def fail(*args):raise OSError('simulated publication interruption')
        monkeypatch.setattr(upload.files,'finish_link',fail)
        with Session(engine) as s:assert upload.complete(s,p.id).status=='uncertain'
        with Session(engine) as s:assert upload.complete(s,p.id).status=='uncertain'
        assert (root/(p.id+'.zip')).exists()
        q=upload.Proposal(id=str(uuid4()),size_bytes=len(data),sha256=sha256(data).hexdigest())
        with Session(engine) as s:upload.begin(s,q);upload.put(s,q.id,part(0,data));assert upload.cancel(s,q.id).status=='cancelled'
        assert not (root/('.'+q.id+'.agent-backup-part')).exists()
    finally:engine.dispose()

def test_changed_or_invalid_parts_fail_closed(tmp_path,monkeypatch):
    engine,root=setup(tmp_path,monkeypatch);data=b'abc';p=upload.Proposal(id=str(uuid4()),size_bytes=3,sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:upload.begin(s,p)
        with Session(engine) as s:
            with pytest.raises(HTTPException):upload.put(s,p.id,upload.Part(offset=0,base64='YWJj',sha256='0'*64))
        with Session(engine) as s:
            with pytest.raises(HTTPException):upload.put(s,p.id,part(1,b'b'))
        with Session(engine) as s:assert upload.read(s,p.id).received_bytes==0
        assert not (root/(p.id+'.zip')).exists()
    finally:engine.dispose()

def test_replaced_stage_is_never_overwritten_or_removed(tmp_path,monkeypatch):
    engine,root=setup(tmp_path,monkeypatch);data=b'abc';p=upload.Proposal(id=str(uuid4()),size_bytes=3,sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:upload.begin(s,p)
        stage=root/('.'+p.id+'.agent-backup-part');stage.rename(root/'moved')
        stage.write_bytes(b'protected');stage.chmod(0o600)
        with Session(engine) as s:
            with pytest.raises(HTTPException) as error:upload.put(s,p.id,part(0,data))
            assert error.value.status_code==409
        with Session(engine) as s:assert upload.cancel(s,p.id).status=='uncertain'
        assert stage.read_bytes()==b'protected'
    finally:engine.dispose()

def test_restore_expires_unfinished_upload_without_staging_data(tmp_path,monkeypatch):
    import sqlite3
    from newsrs.backup_bundle import create_backup,restore_backup
    engine,root=setup(tmp_path,monkeypatch);data=b'abc';p=upload.Proposal(id=str(uuid4()),size_bytes=len(data),sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:upload.begin(s,p);upload.put(s,p.id,part(0,b'a'))
        archive=tmp_path/'archive.zip';create_backup(tmp_path,archive);destination=tmp_path/'restored';restore_backup(archive,destination)
        with sqlite3.connect(destination/'newsrs.sqlite3') as db:
            assert db.execute('SELECT status FROM agent_backup_uploads WHERE id=?',(p.id,)).fetchone()==('expired',)
        assert not (destination/'backups'/('.'+p.id+'.agent-backup-part')).exists()
        with Session(engine) as s:assert upload.read(s,p.id).status=='receiving'
    finally:engine.dispose()

def test_migration_0114_restore_and_downgrade_guard(tmp_path,monkeypatch):
    import sqlite3
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from newsrs.backup_bundle import create_backup,restore_backup
    from newsrs.migrate import upgrade_database
    engine,root=setup(tmp_path,monkeypatch);data=b'abc';p=upload.Proposal(id=str(uuid4()),size_bytes=3,sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:upload.begin(s,p)
        config=Config();config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'newsrs/migrations'))
        with pytest.raises(RuntimeError,match='Cannot discard'):
            with engine.begin() as conn:
                conn.exec_driver_sql('BEGIN IMMEDIATE');config.attributes['connection']=conn;command.downgrade(config,'0114_agent_backup_cleanup')
        with Session(engine) as s:assert upload.read(s,p.id).status=='receiving'
        engine.dispose()
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:db.execute('DROP TABLE IF EXISTS song_wizard_runs');db.execute('DROP TABLE IF EXISTS local_lyric_receipts');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_requests');db.execute('DROP TABLE IF EXISTS agent_work_link_cleanup_policy');db.execute('DROP TABLE agent_backup_uploads');db.execute("UPDATE alembic_version SET version_num='0114_agent_backup_cleanup'")
        archive=tmp_path/'old.zip';create_backup(tmp_path,archive,source_schema='0114_agent_backup_cleanup');upgrade_database(tmp_path/'newsrs.sqlite3');restore_backup(archive,tmp_path/'old-restored')
        for dbpath in (tmp_path/'newsrs.sqlite3',tmp_path/'old-restored'/'newsrs.sqlite3'):
            with sqlite3.connect(dbpath) as db:assert db.execute('SELECT version_num FROM alembic_version').fetchone()[0]=='0125_article_images' and db.execute('SELECT count(*) FROM agent_backup_uploads').fetchone()[0]==0
    finally:engine.dispose()

def test_concurrent_replay_is_single_committed_part(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    engine,root=setup(tmp_path,monkeypatch);data=b'concurrent part';p=upload.Proposal(id=str(uuid4()),size_bytes=len(data),sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:upload.begin(s,p)
        def write(_):
            with Session(engine) as s:return upload.put(s,p.id,part(0,data))
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(write,range(2)))
        assert all(result.received_bytes==len(data) for result in results)
        with Session(engine) as s:assert upload.complete(s,p.id).status=='completed'
        assert (root/(p.id+'.zip')).read_bytes()==data
    finally:engine.dispose()

def test_existing_backup_identifier_is_never_overwritten(tmp_path,monkeypatch):
    engine,root=setup(tmp_path,monkeypatch);data=b'abc';p=upload.Proposal(id=str(uuid4()),size_bytes=3,sha256=sha256(data).hexdigest());target=root/(p.id+'.zip')
    try:
        target.write_bytes(b'existing backup');target.chmod(0o600)
        with Session(engine) as s:
            with pytest.raises(HTTPException) as error:upload.begin(s,p)
            assert error.value.status_code==409
        assert target.read_bytes()==b'existing backup'
    finally:engine.dispose()

def test_upload_api_separates_read_and_write_permissions(tmp_path,monkeypatch):
    from test_agent_audio_api import auth,client
    engine,root=setup(tmp_path,monkeypatch);read='B'*43;write='U'*43
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CATALOG_TOKEN',read);monkeypatch.setenv('NEWSRS_AGENT_BACKUP_UPLOAD_WRITE_TOKEN',write)
    data=b'abc';p=upload.Proposal(id=str(uuid4()),size_bytes=3,sha256=sha256(data).hexdigest());api=client()
    try:
        assert api.post('/api/v1/backup-uploads',headers=auth(read),json=p.model_dump()).status_code==403
        assert api.get('/api/v1/backup-uploads',headers=auth(write)).status_code==403
        assert api.post('/api/v1/backup-uploads',headers={**auth(write),'Origin':'https://example.test'},json=p.model_dump()).status_code==403
        result=api.post('/api/v1/backup-uploads',headers=auth(write),json=p.model_dump())
        assert result.status_code==200 and result.headers['cache-control']=='private, no-store'
        assert api.get('/api/v1/backup-uploads/'+p.id,headers=auth(read)).json()['status']=='receiving'
    finally:api.close();engine.dispose()

def test_local_user_can_inspect_and_cancel_agent_upload(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from newsrs.main import app
    engine,root=setup(tmp_path,monkeypatch);data=b'abc';p=upload.Proposal(id=str(uuid4()),size_bytes=3,sha256=sha256(data).hexdigest());local=TestClient(app)
    try:
        with Session(engine) as s:upload.begin(s,p);upload.put(s,p.id,part(0,b'a'))
        result=local.get('/api/v1/backups/agent-uploads')
        assert result.status_code==200 and result.headers['cache-control']=='private, no-store' and result.json()['items'][0]['received_bytes']==1
        assert local.post('/api/v1/backups/agent-uploads/'+p.id+'/cancel').json()['status']=='cancelled'
        assert not (root/('.'+p.id+'.agent-backup-part')).exists()
        assert local.get('/api/v1/backups/agent-uploads/'+p.id).json()['status']=='cancelled'
    finally:local.close();engine.dispose()
