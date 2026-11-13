"""Restore a verified archive to a new, inactive dataset with durable identity."""
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Literal
from uuid import uuid4
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from newsrs import agent_backup_bytes as archive, agent_backup_verify
from newsrs.music_styles import canonical_id

MAX_REQUESTS = 10000
TIMEOUT = 24 * 60 * 60

class Request(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    verification_id: str
    _ids = field_validator('request_id', 'verification_id')(canonical_id)

class Receipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: str
    verification_id: str
    backup_id: str
    file_version: str = Field(pattern=r'^[0-9a-f]{64}$')
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    status: Literal['running', 'completed', 'uncertain']
    started_at: float = Field(ge=0)
    finished_at: float | None = Field(ge=0)
    _ids = field_validator('id', 'verification_id', 'backup_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if (self.finished_at is None) != (self.status == 'running') or (self.finished_at is not None and self.finished_at < self.started_at):
            raise ValueError('Neplatný stav obnovy.')
        return self

def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_backup_restores WHERE id=:id'), {'id':identifier}).mappings().one_or_none()

def _expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_backup_restores SET status='uncertain',finished_at=MAX(:now,started_at) WHERE status='running' AND started_at<=:cutoff"), {'now':now, 'cutoff':now-TIMEOUT})

def lookup(identifier, session):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE')); _expire(session); row=_row(session,identifier)
    if row is None: raise HTTPException(404, 'Obnova nebyla nalezena.')
    result=Receipt.model_validate(dict(row)); session.commit(); return result

def _restore(receipt):
    from newsrs.backup_api import _directory
    from newsrs.backup_bundle import restore_backup, _rename_noreplace, _fsync_directory
    from newsrs import backup_verify_cleanup as cleanup
    directory=_directory('backups'); restores=_directory('restores'); parent=fd=None
    try:
        parent=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        parent_info=os.fstat(parent)
        if parent_info.st_uid!=os.getuid() or parent_info.st_mode & 0o077: raise OSError('Unsafe directory')
        name=receipt.backup_id+'.zip'
        fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
        before=os.fstat(fd)
        def unchanged():
            return (archive._safe(before) and archive._version(before)==receipt.file_version and
                    archive._signature(before)==archive._signature(os.fstat(fd))==archive._signature(os.stat(name,dir_fd=parent,follow_symlinks=False)))
        if not unchanged(): raise OSError('Changed archive')
        with cleanup.operation_lock(directory):
            if agent_backup_verify._hash_fd(fd,before.st_size)!=receipt.sha256 or not unchanged(): raise OSError('Changed archive')
            with tempfile.TemporaryDirectory(prefix='.newsrs-verify-',dir=directory) as temporary:
                cleanup.mark(Path(temporary),uuid4().hex)
                staging=Path(temporary)/'restored'
                restore_backup(directory/name,staging,source_fd=fd)
                if not unchanged() or agent_backup_verify._hash_fd(fd,before.st_size)!=receipt.sha256 or not unchanged(): raise OSError('Changed archive')
                # The existing no-replace primitive publishes only after all
                # validation. It does not select or activate the new dataset.
                _rename_noreplace(staging,restores/receipt.id)
                _fsync_directory(restores)
    finally:
        if fd is not None: os.close(fd)
        if parent is not None: os.close(parent)

def restore(data, session):
    if not sys.platform.startswith('linux'): raise HTTPException(501,'Agentní obnova je dostupná pouze v Linuxu.')
    session.execute(text('BEGIN IMMEDIATE')); _expire(session); existing=_row(session,data.request_id)
    if existing:
        if existing['verification_id']!=data.verification_id: raise HTTPException(409,'Identifikátor patří jiné obnově.')
        result=Receipt.model_validate(dict(existing));session.commit();return result
    if session.execute(text('SELECT count(*) FROM agent_backup_restores')).scalar_one()>=MAX_REQUESTS: raise HTTPException(409,'Historie obnov je plná.')
    if session.execute(text("SELECT 1 FROM agent_backup_restores WHERE status='running' LIMIT 1")).first(): raise HTTPException(409,'Jiná agentní obnova právě probíhá.')
    verified=agent_backup_verify._row(session,data.verification_id)
    if verified is None or verified['status']!='verified': raise HTTPException(409,'Nejprve je nutné úspěšně ověřit zálohu.')
    checked=agent_backup_verify.Receipt.model_validate(dict(verified))
    session.execute(text("INSERT INTO agent_backup_restores(id,verification_id,backup_id,file_version,sha256,status,started_at) VALUES(:id,:verification,:backup,:version,:digest,'running',:now)"),
                    {'id':data.request_id,'verification':checked.id,'backup':checked.backup_id,'version':checked.file_version,'digest':checked.sha256,'now':time.time()})
    receipt=Receipt.model_validate(dict(_row(session,data.request_id)));session.commit()
    outcome='uncertain'
    try: _restore(receipt);outcome='completed'
    except Exception: pass # An exception after publishing may leave a dataset.
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    session.execute(text("UPDATE agent_backup_restores SET status=:status,finished_at=MAX(:now,started_at) WHERE id=:id AND status='running'"),{'id':data.request_id,'status':outcome,'now':time.time()})
    result=Receipt.model_validate(dict(_row(session,data.request_id)));session.commit();return result

def validate_backup(db):
    rows=db.execute('SELECT * FROM agent_backup_restores LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(rows)>MAX_REQUESTS or sum(row['status']=='running' for row in rows)>1: raise ValueError('Invalid restore history')
    for row in rows:
        receipt=Receipt.model_validate(dict(row))
        verified=db.execute('SELECT * FROM agent_backup_verifications WHERE id=?',(receipt.verification_id,)).fetchone()
        if verified is None: raise ValueError('Missing verification')
        proof=agent_backup_verify.Receipt.model_validate(dict(verified))
        if proof.status!='verified' or (proof.backup_id,proof.file_version,proof.sha256)!=(receipt.backup_id,receipt.file_version,receipt.sha256):
            raise ValueError('Invalid verification link')
