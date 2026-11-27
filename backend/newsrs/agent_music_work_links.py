"""Identify verified redundant work links without exposing filenames or tokens."""
from hashlib import sha256

from newsrs.music_encoding import audio_name
import os
import sys
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from newsrs import orphan_results
from newsrs.db import default_database_path
from newsrs.local_ui_error import LocalUIError
from newsrs.music_lock import quiet_music
from newsrs.music_styles import canonical_id

class Candidate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(pattern=r'^[a-f0-9]{64}$')
    job_id: str
    size_bytes: int = Field(ge=44, le=orphan_results.MAX_WAV_BYTES)
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')
    _id = field_validator('job_id')(canonical_id)

class Candidates(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    items: list[Candidate] = Field(max_length=orphan_results.PARTIAL_RESULT_LIMIT)
    truncated: bool
    @model_validator(mode='after')
    def coherent(self):
        ids = [item.id for item in self.items]
        if ids != sorted(set(ids)) or (self.truncated and len(ids) != orphan_results.PARTIAL_RESULT_LIMIT):
            raise ValueError('Invalid work link candidates')
        return self

def _identity(name, job_id, info):
    identifier = sha256(('newsrs-work-link-id-v1:' + name).encode('ascii')).hexdigest()
    parts = (name, job_id, info.st_dev, info.st_ino, info.st_mode, info.st_uid,
             info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    revision = sha256(('newsrs-work-link-revision-v1:' + ':'.join(map(str, parts))).encode('ascii')).hexdigest()
    return Candidate(id=identifier, job_id=job_id, size_bytes=info.st_size, revision=revision)

def _scan(session, folder):
    rows = orphan_results._completed_publication_links(session, folder)
    found = []
    for name, job_id, dev, ino, encoding in rows:
        part = os.stat(name, dir_fd=folder, follow_symlinks=False)
        final = os.stat(audio_name(job_id, encoding), dir_fd=folder, follow_symlinks=False)
        if (not orphan_results._safe_file(part) or not orphan_results._safe_file(final)
            or part.st_nlink != 2 or final.st_nlink != 2
            or (part.st_dev, part.st_ino) != (dev, ino)
            or (final.st_dev, final.st_ino) != (dev, ino)
            or part.st_size != final.st_size):
            raise HTTPException(409, 'Pracovní odkaz se během kontroly změnil.')
        found.append((name, _identity(name, job_id, part), encoding))
    return found

def candidates(session):
    if not sys.platform.startswith('linux'):
        raise HTTPException(501, 'Kontrola pracovních odkazů je dostupná pouze v Linuxu.')
    try:
        with quiet_music(default_database_path().parent):
            folder = orphan_results._folder()
            if folder is None: return Candidates(items=[], truncated=False)
            try:
                session.execute(text('BEGIN'))
                found = [candidate for _, candidate, _ in _scan(session, folder)]
                session.rollback()
            finally:
                os.close(folder)
    except LocalUIError:
        raise HTTPException(409, 'Hudební proces nebo úklid právě probíhá.') from None
    except OSError:
        raise HTTPException(409, 'Pracovní odkazy nelze bezpečně ověřit.') from None
    found.sort(key=lambda item: item.id)
    return Candidates(items=found[:orphan_results.PARTIAL_RESULT_LIMIT], truncated=len(found)>orphan_results.PARTIAL_RESULT_LIMIT)

def check_or_remove(expected: Candidate, remove: bool):
    """Revalidate under the worker lock; callers journal before requesting removal.

    A failure after unlink can mean that removal happened: callers must retain an
    uncertain result and must not automatically repeat the action.
    """
    if not sys.platform.startswith('linux'):
        raise HTTPException(501, 'Úklid pracovních odkazů je dostupný pouze v Linuxu.')
    from newsrs.db import create_sqlite_engine
    from sqlalchemy.orm import Session
    try:
        with quiet_music(default_database_path().parent):
            folder = orphan_results._folder()
            if folder is None: raise HTTPException(409, 'Pracovní odkaz již nelze ověřit.')
            try:
                engine = create_sqlite_engine(default_database_path())
                try:
                    with Session(engine) as session:
                        session.execute(text('BEGIN'))
                        matches = [(name, candidate, encoding) for name, candidate, encoding in _scan(session, folder) if candidate.id == expected.id]
                        if len(matches) != 1 or matches[0][1] != expected:
                            raise HTTPException(409, 'Pracovní odkaz se změnil nebo již není dostupný.')
                        name, _, encoding = matches[0]
                        # Recheck both names immediately before unlink; outside
                        # processes do not participate in our advisory lock.
                        part = os.stat(name, dir_fd=folder, follow_symlinks=False)
                        final = os.stat(audio_name(expected.job_id, encoding), dir_fd=folder, follow_symlinks=False)
                        if (not orphan_results._safe_file(part) or not orphan_results._safe_file(final)
                            or part.st_nlink != 2 or final.st_nlink != 2
                            or (part.st_dev, part.st_ino) != (final.st_dev, final.st_ino)
                            or _identity(name, expected.job_id, part) != expected):
                            raise HTTPException(409, 'Pracovní odkaz se během kontroly změnil.')
                        if remove:
                            os.unlink(name, dir_fd=folder)
                            os.fsync(folder)
                        session.rollback()
                finally:
                    engine.dispose()
            finally:
                os.close(folder)
    except LocalUIError:
        raise HTTPException(409, 'Hudební proces nebo úklid právě probíhá.') from None
    except OSError:
        raise HTTPException(409, 'Pracovní odkaz nelze bezpečně ověřit nebo úklid potvrdit.') from None
