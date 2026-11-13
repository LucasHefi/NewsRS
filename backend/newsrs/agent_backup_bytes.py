"""Bounded, version-fenced reads of private local backup archives on Linux."""
import base64
import binascii
from hashlib import sha256
import os
import stat
import sys

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from newsrs.backup_bundle import BackupError
from newsrs.music_styles import canonical_id

CHUNK = 256 * 1024
MAX_BYTES = 2**53 - 1


class Chunk(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    backup_id: str
    offset: int = Field(ge=0, lt=MAX_BYTES)
    total_bytes: int = Field(ge=1, le=MAX_BYTES)
    file_version: str = Field(pattern=r'^[0-9a-f]{64}$')
    chunk_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    base64: str = Field(min_length=4, max_length=4*((CHUNK+2)//3))
    next_offset: int | None = Field(ge=1, lt=MAX_BYTES)
    _canonical = field_validator('backup_id')(canonical_id)

    @model_validator(mode='after')
    def coherent(self):
        try:
            raw = base64.b64decode(self.base64, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError('Neplatná část zálohy.') from None
        end = self.offset + len(raw)
        if (not 1 <= len(raw) <= CHUNK or base64.b64encode(raw).decode() != self.base64
            or sha256(raw).hexdigest() != self.chunk_sha256 or end > self.total_bytes
            or self.next_offset != (end if end < self.total_bytes else None)):
            raise ValueError('Neplatná část zálohy.')
        return self


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _version(info):
    return sha256(('newsrs-backup-file-v1:' + ':'.join(str(x) for x in _signature(info))).encode()).hexdigest()


def _safe(info):
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
            and info.st_nlink == 1 and 1 <= info.st_size <= MAX_BYTES)


def read_chunk(identifier, offset, length, expected_version):
    from newsrs.backup_api import _directory
    try:
        canonical_id(identifier)
    except ValueError:
        raise HTTPException(422, 'Neplatný identifikátor zálohy.') from None
    if offset and expected_version is None:
        raise HTTPException(422, 'Pro další část je nutná verze souboru.')
    if not sys.platform.startswith('linux'):
        raise HTTPException(501, 'Agentní čtení zálohy je dostupné pouze v Linuxu.')
    parent = fd = None
    try:
        directory = _directory('backups')
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        parent_info = os.fstat(parent)
        if parent_info.st_uid != os.getuid() or parent_info.st_mode & 0o077:
            raise HTTPException(409, 'Zálohu nelze bezpečně otevřít.')
        name = identifier + '.zip'
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        before = os.fstat(fd)
        if not _safe(before) or _signature(os.stat(name, dir_fd=parent, follow_symlinks=False)) != _signature(before):
            raise HTTPException(409, 'Zálohu nelze bezpečně otevřít.')
        version = _version(before)
        if expected_version is not None and expected_version != version:
            raise HTTPException(409, 'Soubor zálohy se změnil.')
        if offset >= before.st_size:
            raise HTTPException(416, 'Rozsah není dostupný.')
        wanted = min(length, before.st_size - offset)
        raw = os.pread(fd, wanted, offset)
        if (len(raw) != wanted or _signature(os.fstat(fd)) != _signature(before)
            or _signature(os.stat(name, dir_fd=parent, follow_symlinks=False)) != _signature(before)):
            raise HTTPException(409, 'Soubor zálohy se během čtení změnil.')
        end = offset + len(raw)
        return Chunk(backup_id=identifier, offset=offset, total_bytes=before.st_size, file_version=version,
                     chunk_sha256=sha256(raw).hexdigest(), base64=base64.b64encode(raw).decode('ascii'),
                     next_offset=end if end < before.st_size else None)
    except FileNotFoundError:
        raise HTTPException(404, 'Záloha nebyla nalezena.') from None
    except (OSError, BackupError):
        raise HTTPException(409, 'Zálohu nelze bezpečně přečíst.') from None
    finally:
        if fd is not None: os.close(fd)
        if parent is not None: os.close(parent)
