"""Short-lived, bounded snapshots of already verified unregistered WAVs.

The ordinary recovery code validates and copies the source before returning its
descriptor. Snapshots live only in this agent process; nothing is registered or
approved. Expiration uses a monotonic clock and is enforced on every operation.
"""
import base64
from hashlib import sha256
import os
import sys
from threading import Lock, Timer
from time import monotonic
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from newsrs import orphan_results
from newsrs.music_styles import canonical_id
from newsrs.yue_worker import MAX_WAV_BYTES

CHUNK = 256 * 1024
TTL = 600
CAPACITY = 2
_lock = Lock()
_snapshots = {}
_timer = None

class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    snapshot_id: str
    job_id: str
    partial_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    _ids = field_validator('snapshot_id', 'job_id')(canonical_id)

class Snapshot(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    snapshot_id: str
    job_id: str
    partial_id: str | None = Field(pattern=r'^[a-f0-9]{64}$')
    status: Literal['preparing', 'ready']
    size_bytes: int | None = Field(ge=44, le=MAX_WAV_BYTES)
    sha256: str | None = Field(pattern=r'^[a-f0-9]{64}$')
    _ids = field_validator('snapshot_id', 'job_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if (self.status == 'ready') != (self.size_bytes is not None and self.sha256 is not None):
            raise ValueError('Invalid snapshot state')
        if self.status == 'preparing' and (self.size_bytes is not None or self.sha256 is not None):
            raise ValueError('Invalid snapshot state')
        return self

class Chunk(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    snapshot_id: str
    offset: int = Field(ge=0, lt=MAX_WAV_BYTES)
    total_bytes: int = Field(ge=44, le=MAX_WAV_BYTES)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    chunk_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    base64: str = Field(min_length=4, max_length=4*((CHUNK+2)//3))
    next_offset: int | None = Field(ge=1, le=MAX_WAV_BYTES)
    _id = field_validator('snapshot_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        try: raw = base64.b64decode(self.base64, validate=True)
        except ValueError: raise ValueError('Invalid chunk') from None
        end = self.offset + len(raw)
        if (not 1 <= len(raw) <= CHUNK or base64.b64encode(raw).decode() != self.base64
            or sha256(raw).hexdigest() != self.chunk_sha256 or end > self.total_bytes
            or self.next_offset != (end if end < self.total_bytes else None)):
            raise ValueError('Invalid chunk')
        return self

class Release(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    released: bool

def _expire():
    now = monotonic()
    for key, item in list(_snapshots.items()):
        if item['view'].status == 'ready' and now >= item['expires']:
            os.close(item['fd']); del _snapshots[key]

def _schedule_cleanup():
    global _timer
    if _timer is None:
        timer = Timer(30, _expire_later); timer.daemon = True
        _timer = timer
        try: timer.start()
        except BaseException:
            _timer = None
            raise

def _expire_later():
    global _timer
    with _lock:
        _timer = None
        _expire()
        if any(item['view'].status == 'ready' for item in _snapshots.values()): _schedule_cleanup()

def get(identifier: str) -> Snapshot:
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(404, 'Kopie nebyla nalezena.') from None
    with _lock:
        _expire(); item = _snapshots.get(identifier)
        if item is None: raise HTTPException(404, 'Kopie již není dostupná; mohla vypršet nebo se služba restartovala.')
        return item['view']

def begin(data: Proposal, request: Request, session: Session) -> Snapshot:
    if not sys.platform.startswith('linux'):
        raise HTTPException(501, 'Agentní přenos těchto výsledků je dostupný pouze v Linuxu.')
    with _lock:
        _expire(); item = _snapshots.get(data.snapshot_id)
        if item:
            view = item['view']
            if (view.job_id, view.partial_id) != (data.job_id, data.partial_id):
                raise HTTPException(409, 'Identifikátor kopie patří jinému zadání.')
            return view
        if len(_snapshots) >= CAPACITY: raise HTTPException(429, 'Kapacita dočasných kopií je obsazená.')
        view = Snapshot(**data.model_dump(), status='preparing', size_bytes=None, sha256=None)
        _snapshots[data.snapshot_id] = {'view': view}
    fd = None
    try:
        if data.partial_id is None:
            response = orphan_results.download_unregistered(data.job_id, request, session)
        else:
            response = orphan_results.download_partial(data.job_id, data.partial_id, request, session)
        fd = response._fd
        # We own the descriptor now; the HTTP streaming response will not run.
        orphan_results._verify_slots.release()
        size = int(response.headers['content-length']); digest = response.headers['etag'].strip('"')
        ready = Snapshot(**data.model_dump(), status='ready', size_bytes=size, sha256=digest)
        with _lock:
            _schedule_cleanup()
            _snapshots[data.snapshot_id] = {'view': ready, 'fd': fd, 'expires': monotonic() + TTL}
            fd = None
        return ready
    except BaseException:
        with _lock: _snapshots.pop(data.snapshot_id, None)
        raise
    finally:
        if fd is not None: os.close(fd)

def read(identifier: str, offset: int, length: int, expected_sha256: str) -> Chunk:
    with _lock:
        _expire(); item = _snapshots.get(identifier)
        if item is None: raise HTTPException(404, 'Kopie již není dostupná.')
        view = item['view']
        if view.status != 'ready': raise HTTPException(409, 'Kopie se dosud připravuje.')
        if view.sha256 != expected_sha256: raise HTTPException(409, 'Kontrolní součet kopie nesouhlasí.')
        if offset >= view.size_bytes: raise HTTPException(416, 'Rozsah není dostupný.')
        try: raw = os.pread(item['fd'], min(length, view.size_bytes-offset), offset)
        except OSError: raise HTTPException(409, 'Kopii nelze bezpečně přečíst.') from None
        if len(raw) != min(length, view.size_bytes-offset): raise HTTPException(409, 'Kopie není úplná.')
        item['expires'] = monotonic() + TTL
        end = offset + len(raw)
        return Chunk(snapshot_id=identifier, offset=offset, total_bytes=view.size_bytes, sha256=view.sha256,
                     chunk_sha256=sha256(raw).hexdigest(), base64=base64.b64encode(raw).decode('ascii'),
                     next_offset=end if end < view.size_bytes else None)

def release(identifier: str):
    with _lock:
        _expire(); item = _snapshots.get(identifier)
        if item is None: return Release(released=False)
        if item['view'].status != 'ready': raise HTTPException(409, 'Kopie se dosud připravuje.')
        os.close(item['fd']); del _snapshots[identifier]
        return Release(released=True)
