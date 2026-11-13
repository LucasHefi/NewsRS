"""Read-only observation needed to review a managed YuE2 model removal."""
import os
import sys
import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.agent_hls_status import _dataset_tag
from newsrs.db import default_database_path
from newsrs.model_catalog import MODEL_IDS, REVISION
from newsrs.model_downloads import DownloadError, _check_directory, _open_owned
from newsrs.model_lifecycle import file_identity
from newsrs.models import GenerationJob
from newsrs.models_api import ModelId


class Context(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    model: ModelId
    state: Literal['present', 'absent', 'unsafe', 'unavailable', 'unsupported']
    identity: str | None = Field(pattern=r'^[0-9a-f]{64}$')
    size_bytes: int | None = Field(ge=0, le=2**53-1)
    active_jobs: bool
    observed_at: float = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode='after')
    def coherent(self):
        if self.state == 'present':
            if self.identity is None or self.size_bytes is None: raise ValueError('Neúplný stav modelu.')
        elif self.identity is not None or self.size_bytes is not None:
            raise ValueError('Neočekávané údaje modelu.')
        return self


def _file_snapshot(model: ModelId):
    if not sys.platform.startswith('linux'): return 'unsupported', None, None
    fd = file_fd = None
    try:
        fd = os.open(default_database_path().parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        _check_directory(fd)
        for part in ('models', 'yue2-gguf', REVISION):
            try: child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except FileNotFoundError: return 'absent', None, None
            try: _check_directory(child)
            except BaseException:
                os.close(child); raise
            os.close(fd); fd = child
        name = MODEL_IDS[model].name
        try: first = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError: return 'absent', None, None
        try: file_fd = _open_owned(fd, name, os.O_RDONLY)
        except DownloadError: return 'unsafe', None, None
        opened = os.fstat(file_fd)
        after = os.stat(name, dir_fd=fd, follow_symlinks=False)
        identity = file_identity(name, opened)
        if file_identity(name, first) != identity or file_identity(name, after) != identity:
            return 'unavailable', None, None
        if not 0 <= opened.st_size <= 2**53-1: return 'unsafe', None, None
        return 'present', identity, opened.st_size
    except (OSError, DownloadError, ValueError):
        return 'unavailable', None, None
    finally:
        if file_fd is not None: os.close(file_fd)
        if fd is not None: os.close(fd)


def snapshot(model: ModelId, session: Session) -> Context:
    dataset = _dataset_tag()
    session.execute(text('BEGIN'))
    try:
        active = session.scalar(select(GenerationJob.id).where(
            GenerationJob.engine.in_(['yue2','yue2_len']), GenerationJob.model == model,
            GenerationJob.status.in_(['queued','running','cancel_requested'])).limit(1)) is not None
        state, identity, size = _file_snapshot(model)
        if dataset != _dataset_tag(): raise HTTPException(409, 'Datová složka se změnila.')
        result = Context(model=model, state=state, identity=identity, size_bytes=size, active_jobs=active, observed_at=time.time())
        session.commit(); return result
    except BaseException:
        session.rollback(); raise
