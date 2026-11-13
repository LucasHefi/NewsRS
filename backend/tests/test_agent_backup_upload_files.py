"""Staging primitives never overwrite an existing backup or invent committed bytes."""
import os
from hashlib import sha256
from uuid import uuid4
import pytest
from newsrs import agent_backup_upload_files as upload

@pytest.fixture
def directory(tmp_path):
    tmp_path.chmod(0o700);fd=os.open(tmp_path,os.O_RDONLY|os.O_DIRECTORY)
    try:yield tmp_path,fd
    finally:os.close(fd)

def test_replay_reconcile_and_publish(directory):
    root,parent=directory;identifier=str(uuid4());data=b'valid synthetic archive bytes';digest=sha256(data).hexdigest();identity=upload.create_stage(parent,identifier)
    assert upload.write_part(parent,identifier,identity,0,0,data[:9],len(data))==9
    assert upload.write_part(parent,identifier,identity,9,0,data[:9],len(data))==9
    with pytest.raises(upload.UploadConflict):upload.write_part(parent,identifier,identity,9,0,b'bad',len(data))
    stage=root/('.'+identifier+'.agent-backup-part')
    with stage.open('ab') as f:f.write(b'uncommitted after crash')
    assert upload.write_part(parent,identifier,identity,9,9,data[9:],len(data))==len(data)
    with pytest.raises(upload.UploadConflict):upload.link_complete(parent,identifier,identity,len(data),'0'*64)
    assert not (root/(identifier+'.zip')).exists()
    upload.link_complete(parent,identifier,identity,len(data),digest)
    assert stage.exists() and (root/(identifier+'.zip')).read_bytes()==data
    upload.finish_link(parent,identifier,identity)
    assert not stage.exists() and (root/(identifier+'.zip')).stat().st_nlink==1

def test_collision_does_not_replace_existing_backup(directory):
    root,parent=directory;identifier=str(uuid4());data=b'synthetic';target=root/(identifier+'.zip')
    target.write_bytes(b'existing');target.chmod(0o600);identity=upload.create_stage(parent,identifier)
    upload.write_part(parent,identifier,identity,0,0,data,len(data))
    with pytest.raises(upload.UploadConflict):upload.link_complete(parent,identifier,identity,len(data),sha256(data).hexdigest())
    assert target.read_bytes()==b'existing'
    assert (root/('.'+identifier+'.agent-backup-part')).read_bytes()==data

def test_symlink_and_hardlink_stages_are_rejected(directory):
    root,parent=directory;identifier=str(uuid4());stage=root/('.'+identifier+'.agent-backup-part');other=root/'private'
    other.write_bytes(b'protected');other.chmod(0o600);identity=(os.fstat(parent).st_dev,1);stage.symlink_to(other)
    with pytest.raises((OSError,upload.UnsafeUpload)):upload.write_part(parent,identifier,identity,0,0,b'x',1)
    stage.unlink();os.link(other,stage)
    with pytest.raises(upload.UnsafeUpload):upload.write_part(parent,identifier,identity,0,0,b'x',1)
    assert other.read_bytes()==b'protected'

def test_rejects_missing_bytes_overlap_and_invalid_identity(directory):
    root,parent=directory;identifier=str(uuid4());identity=upload.create_stage(parent,identifier);upload.write_part(parent,identifier,identity,0,0,b'abcd',10)
    for committed,offset,data in [(4,3,b'xy'),(4,5,b'x'),(5,5,b'x')]:
        with pytest.raises(upload.UploadConflict):upload.write_part(parent,identifier,identity,committed,offset,data,10)
    with pytest.raises(upload.UnsafeUpload):upload.write_part(parent,'../other',identity,0,0,b'x',1)
    assert (root/('.'+identifier+'.agent-backup-part')).read_bytes()==b'abcd'
