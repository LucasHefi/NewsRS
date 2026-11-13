"""Recoverable verification using an isolated, disposable test restore."""
from hashlib import sha256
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
from newsrs import agent_backup_bytes as archive
from newsrs.music_styles import canonical_id

MAX_REQUESTS = 10000
TIMEOUT = 24 * 60 * 60

class Context(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    backup_id: str
    file_version: str = Field(pattern=r'^[0-9a-f]{64}$')
    total_bytes: int = Field(ge=1, le=archive.MAX_BYTES)
    _id = field_validator('backup_id')(canonical_id)

class Request(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    backup_id: str
    file_version: str = Field(pattern=r'^[0-9a-f]{64}$')
    _ids = field_validator('request_id', 'backup_id')(canonical_id)

class Receipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: str
    backup_id: str
    file_version: str = Field(pattern=r'^[0-9a-f]{64}$')
    status: Literal['running', 'verified', 'failed', 'uncertain']
    sha256: str | None = Field(pattern=r'^[0-9a-f]{64}$')
    started_at: float = Field(ge=0)
    finished_at: float | None = Field(ge=0)
    _ids = field_validator('id', 'backup_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if ((self.finished_at is None) != (self.status == 'running') or
            (self.sha256 is not None) != (self.status == 'verified') or
            (self.finished_at is not None and self.finished_at < self.started_at)):
            raise ValueError('Neplatný výsledek kontroly.')
        return self

def context(identifier):
    item = archive.read_chunk(identifier, 0, 1, None)
    return Context(backup_id=item.backup_id, file_version=item.file_version, total_bytes=item.total_bytes)

def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_backup_verifications WHERE id=:id'), {'id':identifier}).mappings().one_or_none()

def _expire(session):
    now = time.time()
    session.execute(text("UPDATE agent_backup_verifications SET status='uncertain',finished_at=MAX(:now,started_at) WHERE status='running' AND started_at<=:cutoff"), {'now':now, 'cutoff':now-TIMEOUT})

def lookup(identifier, session):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE')); _expire(session); row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Kontrola nebyla nalezena.')
    result = Receipt.model_validate(dict(row)); session.commit(); return result

def _hash_fd(fd, size):
    digest = sha256(); offset = 0
    while offset < size:
        raw = os.pread(fd, min(1024*1024, size-offset), offset)
        if not raw: raise OSError('Short archive')
        digest.update(raw); offset += len(raw)
    return digest.hexdigest()

def _verify(data):
    from newsrs.backup_api import _directory
    from newsrs.backup_bundle import restore_backup
    from newsrs import backup_verify_cleanup as cleanup
    directory = _directory('backups'); parent = fd = None
    try:
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        info = os.fstat(parent)
        if info.st_uid != os.getuid() or info.st_mode & 0o077: raise OSError('Unsafe directory')
        name = data.backup_id + '.zip'
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        before = os.fstat(fd)
        def unchanged():
            return (archive._safe(before) and archive._version(before) == data.file_version and
                    archive._signature(before) == archive._signature(os.fstat(fd)) == archive._signature(os.stat(name, dir_fd=parent, follow_symlinks=False)))
        if not unchanged(): raise OSError('Changed archive')
        with cleanup.operation_lock(directory):
            first = _hash_fd(fd, before.st_size)
            if not unchanged(): raise OSError('Changed archive')
            with tempfile.TemporaryDirectory(prefix='.newsrs-verify-', dir=directory) as temporary:
                cleanup.mark(Path(temporary), uuid4().hex)
                restore_backup(directory / name, Path(temporary) / 'restored', source_fd=fd)
                if not unchanged() or _hash_fd(fd, before.st_size) != first or not unchanged(): raise OSError('Changed archive')
        return first
    finally:
        if fd is not None: os.close(fd)
        if parent is not None: os.close(parent)

def verify(data, session):
    if not sys.platform.startswith('linux'): raise HTTPException(501, 'Agentní kontrola zálohy je dostupná pouze v Linuxu.')
    session.execute(text('BEGIN IMMEDIATE')); _expire(session); existing = _row(session, data.request_id)
    if existing:
        if (existing['backup_id'],existing['file_version']) != (data.backup_id,data.file_version): raise HTTPException(409, 'Identifikátor patří jiné kontrole.')
        result = Receipt.model_validate(dict(existing)); session.commit(); return result
    if session.execute(text('SELECT count(*) FROM agent_backup_verifications')).scalar_one() >= MAX_REQUESTS: raise HTTPException(409, 'Historie kontrol je plná.')
    if session.execute(text("SELECT 1 FROM agent_backup_verifications WHERE status='running' LIMIT 1")).first(): raise HTTPException(409, 'Jiná agentní kontrola právě probíhá.')
    session.execute(text("INSERT INTO agent_backup_verifications(id,backup_id,file_version,status,started_at) VALUES(:id,:backup,:version,'running',:now)"),
                    {'id':data.request_id, 'backup':data.backup_id, 'version':data.file_version, 'now':time.time()})
    session.commit(); digest = None
    try: digest = _verify(data); outcome = 'verified'
    except Exception: outcome = 'failed'
    session.execute(text('BEGIN IMMEDIATE')); _expire(session)
    session.execute(text("UPDATE agent_backup_verifications SET status=:status,sha256=:digest,finished_at=MAX(:now,started_at) WHERE id=:id AND status='running'"),
                    {'status':outcome, 'digest':digest, 'now':time.time(), 'id':data.request_id})
    result = Receipt.model_validate(dict(_row(session,data.request_id))); session.commit(); return result

def validate_backup(db):
    rows = db.execute('SELECT * FROM agent_backup_verifications LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(rows) > MAX_REQUESTS or sum(row['status']=='running' for row in rows) > 1: raise ValueError('Invalid verification history')
    for row in rows: Receipt.model_validate(dict(row))
