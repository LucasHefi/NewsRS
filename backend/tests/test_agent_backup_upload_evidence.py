"""Recovery observations are scoped, non-mutating and describe only metadata."""
from hashlib import sha256
from uuid import uuid4
from sqlalchemy import text
from sqlalchemy.orm import Session
import pytest
from newsrs import agent_backup_upload as upload,agent_backup_upload_evidence as evidence
from test_agent_backup_upload_core import setup,part
from test_agent_audio_api import auth,client

def test_busy_completed_and_replaced_file(tmp_path,monkeypatch):
    engine,root=setup(tmp_path,monkeypatch);data=b'synthetic';p=upload.Proposal(id=str(uuid4()),size_bytes=len(data),sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:upload.begin(s,p)
        with Session(engine) as s:busy=evidence.inspect(s,p.id)
        assert busy.state=='busy' and busy.archive is None and busy.staging is None
        with Session(engine) as s:upload.put(s,p.id,part(0,data));assert upload.complete(s,p.id).status=='completed'
        with Session(engine) as s:observed=evidence.inspect(s,p.id)
        assert observed.state=='observed' and observed.staging.state=='missing'
        assert observed.archive.state=='matches_identity' and observed.archive.size_bytes==len(data) and observed.archive.links==1
        target=root/(p.id+'.zip')
        with target.open('rb'):
            target.unlink();target.write_bytes(b'other');target.chmod(0o600)
            with Session(engine) as s:changed=evidence.inspect(s,p.id)
        assert changed.archive.state=='different_or_unsafe' and changed.archive.size_bytes is None
        assert target.read_bytes()==b'other'
    finally:engine.dispose()

def test_uncertain_two_links_and_scopes(tmp_path,monkeypatch):
    engine,root=setup(tmp_path,monkeypatch);data=b'synthetic';p=upload.Proposal(id=str(uuid4()),size_bytes=len(data),sha256=sha256(data).hexdigest())
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CATALOG_TOKEN','B'*43);monkeypatch.setenv('NEWSRS_AGENT_BACKUP_UPLOAD_WRITE_TOKEN','U'*43)
    api=client()
    try:
        with Session(engine) as s:upload.begin(s,p);upload.put(s,p.id,part(0,data))
        monkeypatch.setattr(upload.files,'finish_link',lambda *_:(_ for _ in ()).throw(OSError('simulated crash')))
        with Session(engine) as s:assert upload.complete(s,p.id).status=='uncertain'
        path='/api/v1/backup-uploads/'+p.id+'/evidence'
        assert api.get(path,headers=auth('U'*43)).status_code==403
        response=api.get(path,headers=auth('B'*43));assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
        body=response.json();assert body['state']=='observed' and body['receipt']['status']=='uncertain'
        assert body['archive']['state']==body['staging']['state']=='matches_identity' and body['archive']['links']==2
        assert str(tmp_path) not in response.text and 'synthetic' not in response.text
        assert (root/(p.id+'.zip')).exists() and (root/('.'+p.id+'.agent-backup-part')).exists()
    finally:api.close();engine.dispose()

@pytest.mark.parametrize('column,value',[('updated_at','2099-01-01T00:00:00+00:00'),('stage_ino',123456789)])
def test_changed_receipt_discards_observation(tmp_path,monkeypatch,column,value):
    engine,root=setup(tmp_path,monkeypatch);data=b'x';p=upload.Proposal(id=str(uuid4()),size_bytes=1,sha256=sha256(data).hexdigest())
    try:
        with Session(engine) as s:upload.begin(s,p);upload.put(s,p.id,part(0,data));upload.complete(s,p.id)
        original=evidence._file;called=[]
        def change(parent,name,identity):
            observation=original(parent,name,identity)
            if not called:
                called.append(True)
                with engine.begin() as conn:conn.execute(text(f'UPDATE agent_backup_uploads SET {column}=:value WHERE id=:id'),{'id':p.id,'value':value})
            return observation
        monkeypatch.setattr(evidence,'_file',change)
        with Session(engine) as s:result=evidence.inspect(s,p.id)
        assert result.state=='changed' and result.staging is None and result.archive is None
    finally:engine.dispose()
