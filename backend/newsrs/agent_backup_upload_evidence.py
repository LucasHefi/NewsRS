"""Read-only, point-in-time metadata for an upload's two possible files."""
from datetime import datetime,timezone
from typing import Literal
import os,stat
from pydantic import BaseModel,ConfigDict,Field,model_validator
from sqlalchemy import text
from newsrs import agent_backup_upload as upload
from newsrs import agent_backup_upload_files as files
from newsrs.backup_bundle import BackupError

class FileEvidence(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state:Literal['matches_identity','missing','different_or_unsafe','unavailable']
    size_bytes:int|None=Field(ge=0,le=files.MAX_UPLOAD)
    links:int|None=Field(ge=1,le=2)
    @model_validator(mode='after')
    def coherent(self):
        if self.state=='matches_identity':
            if self.size_bytes is None or self.links is None:raise ValueError('Missing metadata')
        elif self.size_bytes is not None or self.links is not None:raise ValueError('Unexpected metadata')
        return self

class Evidence(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    receipt:upload.Receipt
    state:Literal['observed','busy','changed','unavailable']
    checked_at:str
    staging:FileEvidence|None
    archive:FileEvidence|None
    @model_validator(mode='after')
    def coherent(self):
        parsed=datetime.fromisoformat(self.checked_at)
        if parsed.utcoffset() is None or parsed.utcoffset().total_seconds()!=0 or parsed.isoformat()!=self.checked_at:raise ValueError('Invalid observation time')
        if (self.state=='observed') != (self.staging is not None and self.archive is not None):raise ValueError('Invalid file observations')
        if self.state!='observed' and (self.staging is not None or self.archive is not None):raise ValueError('Unexpected observations')
        if self.state=='busy' and self.receipt.status not in ('receiving','publishing','cancelling'):raise ValueError('Invalid busy state')
        if self.state=='observed' and self.receipt.status in ('receiving','publishing','cancelling'):raise ValueError('Active upload cannot be inspected')
        return self

def _file(parent,name,identity):
    try:info=os.stat(name,dir_fd=parent,follow_symlinks=False)
    except FileNotFoundError:return FileEvidence(state='missing',size_bytes=None,links=None)
    except OSError:return FileEvidence(state='unavailable',size_bytes=None,links=None)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink not in (1,2)
        or (info.st_dev,info.st_ino)!=identity or not 0<=info.st_size<=files.MAX_UPLOAD):
        return FileEvidence(state='different_or_unsafe',size_bytes=None,links=None)
    return FileEvidence(state='matches_identity',size_bytes=info.st_size,links=info.st_nlink)

def inspect(session,identifier):
    session.execute(text('BEGIN IMMEDIATE'));upload._expire(session);row=upload._row(session,identifier)
    before=upload._view(row);identity=(row['stage_dev'],row['stage_ino']);session.commit()
    stamp=lambda:datetime.now(timezone.utc).isoformat()
    if before.status in ('receiving','publishing','cancelling'):
        return Evidence(receipt=before,state='busy',checked_at=stamp(),staging=None,archive=None)
    try:
        with files.directory() as parent:
            stage,archive=files._name(identifier)
            a=_file(parent,stage,identity);b=_file(parent,archive,identity)
        state='observed'
    except (OSError,BackupError,files.UnsafeUpload,ValueError):
        state='unavailable';a=b=None
    observed=stamp()
    session.execute(text('BEGIN IMMEDIATE'));upload._expire(session);row=upload._row(session,identifier)
    after=upload._view(row);after_identity=(row['stage_dev'],row['stage_ino']);session.commit()
    if after!=before or after_identity!=identity:return Evidence(receipt=after,state='changed',checked_at=observed,staging=None,archive=None)
    return Evidence(receipt=after,state=state,checked_at=observed,staging=a,archive=b)
