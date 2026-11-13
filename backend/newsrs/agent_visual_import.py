"""Resumable, idempotent local agent import of private visual assets.

SQLite serializes transitions, while fsync precedes advancing the durable offset.
A crash may leave extra staging bytes or a published orphan; retries reconcile
those conservatively without overwriting a file or replaying an import.
"""
import base64
import binascii
from datetime import datetime, timezone
from hashlib import sha256
import os
import re
import stat
import sys
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text

from newsrs import visual_media
from newsrs.music_styles import canonical_id

CHUNK = 256 * 1024
MAX_OPEN = 2
MAX_RECEIPTS = 50000

class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    title: str = Field(min_length=1, max_length=200)
    size_bytes: int = Field(ge=1, le=visual_media.MAX_FILE)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    _id = field_validator('id')(canonical_id)

    @field_validator('title')
    @classmethod
    def valid_title(cls, value):
        if value != value.strip() or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise ValueError('Neplatný název souboru.')
        return value

class Part(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    offset: int = Field(ge=0, lt=visual_media.MAX_FILE)
    base64: str = Field(min_length=4, max_length=4*((CHUNK+2)//3))
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')

    def content(self):
        try:
            raw = base64.b64decode(self.base64, validate=True)
        except (ValueError, binascii.Error):
            raise HTTPException(422, 'Neplatná část souboru.') from None
        if not 1 <= len(raw) <= CHUNK or base64.b64encode(raw).decode('ascii') != self.base64 or sha256(raw).hexdigest() != self.sha256:
            raise HTTPException(422, 'Neplatná část souboru.')
        return raw

class Receipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    title: str
    size_bytes: int
    sha256: str
    received_bytes: int
    status: Literal['receiving','completed','cancelled','expired']
    media_type: Literal['image/png','image/jpeg','image/webp','video/mp4','video/webm'] | None
    created_at: str
    updated_at: str

    @model_validator(mode='after')
    def coherent(self):
        Proposal(id=self.id, title=self.title, size_bytes=self.size_bytes, sha256=self.sha256)
        if not 0 <= self.received_bytes <= self.size_bytes:
            raise ValueError('Neplatná délka importu.')
        if self.status == 'completed':
            if self.received_bytes != self.size_bytes or self.media_type is None:
                raise ValueError('Neplatný dokončený import.')
        elif self.media_type is not None:
            raise ValueError('Neplatný stav importu.')
        for value in (self.created_at, self.updated_at):
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError('Neplatný čas importu.')
        return self

class OpenImports(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    items: list[Receipt] = Field(max_length=MAX_OPEN)

    @model_validator(mode='after')
    def active_only(self):
        if any(item.status != 'receiving' for item in self.items):
            raise ValueError('Neplatný seznam otevřených importů.')
        return self


def _now():
    return datetime.now(timezone.utc).isoformat()


def _identifier(value):
    try: return canonical_id(value)
    except ValueError: raise HTTPException(422, 'Neplatné UUID importu.') from None


def _row(session, identifier):
    row = session.execute(text('SELECT * FROM agent_visual_imports WHERE id=:id'), {'id': _identifier(identifier)}).mappings().one_or_none()
    if row is None: raise HTTPException(404, 'Import nebyl nalezen.')
    return row


def _receipt(row):
    return Receipt.model_validate(dict(row))


def get(session, identifier):
    return _receipt(_row(session, identifier))

def list_open(session):
    rows = session.execute(text("SELECT * FROM agent_visual_imports WHERE status='receiving' ORDER BY created_at,id LIMIT :limit"), {'limit': MAX_OPEN + 1}).mappings().all()
    if len(rows) > MAX_OPEN: raise HTTPException(409, 'Příliš mnoho otevřených importů vyžaduje kontrolu.')
    return OpenImports(items=[_receipt(row) for row in rows])


def begin(session, proposal):
    session.execute(text('BEGIN IMMEDIATE'))
    existing = session.execute(text('SELECT * FROM agent_visual_imports WHERE id=:id'), {'id': proposal.id}).mappings().one_or_none()
    if existing:
        if (existing['title'], existing['size_bytes'], existing['sha256']) != (proposal.title, proposal.size_bytes, proposal.sha256):
            raise HTTPException(409, 'UUID již patří jinému importu.')
        session.commit(); return _receipt(existing)
    if sys.platform == 'win32': raise HTTPException(501, 'Agentní import ve Windows zatím není dostupný.')
    if session.execute(text('SELECT count(*) FROM agent_visual_imports')).scalar_one() >= MAX_RECEIPTS:
        raise HTTPException(409, 'Byl dosažen limit historie importů.')
    if session.execute(text("SELECT count(*) FROM agent_visual_imports WHERE status='receiving'")).scalar_one() >= MAX_OPEN:
        raise HTTPException(409, 'Nejprve dokončete nebo zrušte rozpracovaný import.')
    if session.execute(text('SELECT 1 FROM visual_assets WHERE id=:id'), {'id': proposal.id}).first():
        raise HTTPException(409, 'UUID již patří jinému médiu.')
    directory = visual_media._directory(True)
    try:
        visual_media._space(directory, proposal.size_bytes)
        # Existing files are never adopted at begin; a crashed begin cannot leave
        # a file because the stage is created only by the first chunk.
        for name in ('.' + proposal.id + '.agent-part', proposal.id + '.bin'):
            try: os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError: continue
            raise HTTPException(409, 'UUID koliduje se souborem na disku.')
    finally: os.close(directory)
    stamp = _now()
    args = proposal.model_dump() | {'created': stamp}
    session.execute(text("""INSERT INTO agent_visual_imports
        (id,title,size_bytes,sha256,received_bytes,status,media_type,created_at,updated_at)
        VALUES (:id,:title,:size_bytes,:sha256,0,'receiving',NULL,:created,:created)"""), args)
    result = _receipt(_row(session, proposal.id)); session.commit(); return result


def _stage(directory, row, create):
    name = '.' + row['id'] + '.agent-part'
    flags = os.O_RDWR | os.O_NOFOLLOW
    fd = None
    try:
        try: fd = os.open(name, flags, dir_fd=directory)
        except FileNotFoundError:
            if not create or row['received_bytes'] != 0: raise
            fd = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
            os.fsync(directory)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            os.close(fd); fd = None; raise HTTPException(409, 'Rozpracovaný soubor není bezpečný.')
        return fd
    except OSError:
        if fd is not None: os.close(fd)
        raise HTTPException(409, 'Rozpracovaný soubor nelze bezpečně otevřít.') from None


def _reconcile(fd, received):
    size = os.fstat(fd).st_size
    if size < received: raise HTTPException(409, 'Rozpracovaný soubor je neúplný.')
    if size > received:
        os.ftruncate(fd, received); os.fsync(fd)


def put_part(session, identifier, part):
    raw = part.content()
    session.execute(text('BEGIN IMMEDIATE')); row = _row(session, identifier)
    if row['status'] != 'receiving': raise HTTPException(409, 'Import již nepřijímá části.')
    if part.offset + len(raw) > row['size_bytes']: raise HTTPException(422, 'Část přesahuje délku souboru.')
    if part.offset > row['received_bytes']: raise HTTPException(409, 'Část nenavazuje na potvrzená data.')
    if part.offset < row['received_bytes'] and part.offset + len(raw) > row['received_bytes']:
        raise HTTPException(409, 'Část překrývá hranici potvrzených dat.')
    directory = visual_media._directory(False); fd = None
    try:
        fd = _stage(directory, row, True); _reconcile(fd, row['received_bytes'])
        os.lseek(fd, part.offset, os.SEEK_SET)
        if part.offset < row['received_bytes']:
            if os.read(fd, len(raw)) != raw: raise HTTPException(409, 'Opakovaná část se liší od uložené.')
        else:
            visual_media._space(directory, len(raw)); visual_media._write_all(fd, raw); os.fsync(fd)
            session.execute(text('UPDATE agent_visual_imports SET received_bytes=:end,updated_at=:now WHERE id=:id'),
                            {'end': part.offset + len(raw), 'now': _now(), 'id': row['id']})
        result = _receipt(_row(session, row['id'])); session.commit(); return result
    except OSError:
        raise HTTPException(409, 'Část souboru nelze bezpečně uložit.') from None
    finally:
        if fd is not None: os.close(fd)
        os.close(directory)


def _final_info(directory, row):
    """Verify an already published file and derive type from its bytes."""
    fd = visual_media._open_asset({'id': row['id'], 'size_bytes': row['size_bytes'], 'sha256': row['sha256']})
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        kind = visual_media._media_type(os.read(fd, 16))
        if kind is None: raise HTTPException(415, 'Podporovány jsou PNG, JPEG, WebP, MP4 a WebM.')
        return kind
    finally: os.close(fd)


def _recover_link(directory, row):
    """Resolve a crash between link and unlink only for the exact same inode."""
    stage = '.' + row['id'] + '.agent-part'; final = row['id'] + '.bin'
    try:
        before = os.stat(stage, dir_fd=directory, follow_symlinks=False)
        target = os.stat(final, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError: return
    if (before.st_dev, before.st_ino) == (target.st_dev, target.st_ino):
        if not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_mode & 0o077 or before.st_nlink != 2:
            raise HTTPException(409, 'Soubor importu nelze bezpečně obnovit.')
        os.unlink(stage, dir_fd=directory); os.fsync(directory)


def complete(session, identifier):
    session.execute(text('BEGIN IMMEDIATE')); row = _row(session, identifier)
    if row['status'] == 'completed':
        result = _receipt(row); session.commit(); return result
    if row['status'] != 'receiving' or row['received_bytes'] != row['size_bytes']:
        raise HTTPException(409, 'Import není úplný nebo už není aktivní.')
    if sys.platform == 'win32': raise HTTPException(501, 'Agentní import ve Windows zatím není dostupný.')
    directory = visual_media._directory(False); fd = None
    stage = '.' + row['id'] + '.agent-part'; final = row['id'] + '.bin'
    try:
        if session.execute(text('SELECT 1 FROM visual_assets WHERE id=:id'), {'id': row['id']}).first():
            raise HTTPException(409, 'UUID již patří jinému médiu.')
        if session.execute(text('SELECT count(*) FROM visual_assets')).scalar_one() >= visual_media.MAX_ASSETS:
            raise HTTPException(409, 'Knihovna dosáhla limitu souborů.')
        _recover_link(directory, row)
        try: os.stat(final, dir_fd=directory, follow_symlinks=False); published = True
        except FileNotFoundError: published = False
        if not published:
            fd = _stage(directory, row, False); _reconcile(fd, row['received_bytes'])
            os.lseek(fd, 0, os.SEEK_SET); digest = sha256(); head = b''
            while block := os.read(fd, 1024*1024):
                if len(head) < 16: head += block[:16-len(head)]
                digest.update(block)
            if digest.hexdigest() != row['sha256']: raise HTTPException(409, 'Otisk souboru neodpovídá zadání.')
            if visual_media._media_type(head) is None: raise HTTPException(415, 'Podporovány jsou PNG, JPEG, WebP, MP4 a WebM.')
            os.fsync(fd); os.close(fd); fd = None
            os.link(stage, final, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            os.unlink(stage, dir_fd=directory); os.fsync(directory)
        kind = _final_info(directory, row)
        # Never remove the published file on an ambiguous DB commit failure.
        created = _now()
        session.execute(text('INSERT INTO visual_assets (id,title,media_type,size_bytes,sha256,created_at) VALUES (:id,:title,:kind,:size,:sha,:created)'),
                        {'id': row['id'], 'title': row['title'], 'kind': kind, 'size': row['size_bytes'], 'sha': row['sha256'], 'created': created})
        session.execute(text("UPDATE agent_visual_imports SET status='completed',media_type=:kind,updated_at=:now WHERE id=:id"),
                        {'kind': kind, 'now': created, 'id': row['id']})
        result = _receipt(_row(session, row['id'])); session.commit(); return result
    except OSError:
        raise HTTPException(409, 'Soubor nelze bezpečně dokončit.') from None
    finally:
        if fd is not None: os.close(fd)
        os.close(directory)


def cancel(session, identifier):
    session.execute(text('BEGIN IMMEDIATE')); row = _row(session, identifier)
    if row['status'] == 'completed': raise HTTPException(409, 'Dokončený import nelze zrušit.')
    if row['status'] == 'receiving':
        # A final file without a committed asset row may be a crash orphan.
        # Cancel the receipt but retain that file for manual inspection.
        session.execute(text("UPDATE agent_visual_imports SET status='cancelled',updated_at=:now WHERE id=:id"),
                        {'id': row['id'], 'now': _now()})
    result = _receipt(_row(session, row['id'])); session.commit()
    # Cancellation is durable first. Failed cleanup leaves only a private orphan.
    try:
        directory = visual_media._directory(False)
        try:
            try: fd = _stage(directory, row, False)
            except HTTPException: fd = None
            if fd is not None:
                try:
                    opened = os.fstat(fd)
                    current = os.stat('.' + row['id'] + '.agent-part', dir_fd=directory, follow_symlinks=False)
                    if (opened.st_dev, opened.st_ino) == (current.st_dev, current.st_ino):
                        os.unlink('.' + row['id'] + '.agent-part', dir_fd=directory); os.fsync(directory)
                finally: os.close(fd)
        finally: os.close(directory)
    except (OSError, HTTPException): pass
    return result


def validate_backup(db):
    """Reject malformed receipts before trusting a backup or restoring it."""
    rows = db.execute('SELECT * FROM agent_visual_imports LIMIT ?', (MAX_RECEIPTS + 1,)).fetchall()
    if len(rows) > MAX_RECEIPTS: raise ValueError('too many imports')
    active = 0
    for row in rows:
        data = dict(row); proposal = Proposal.model_validate({key: data[key] for key in ('id','title','size_bytes','sha256')})
        receipt = Receipt.model_validate(data)
        for key in ('created_at','updated_at'):
            parsed = datetime.fromisoformat(data[key].replace('Z','+00:00'))
            if parsed.tzinfo is None: raise ValueError('missing timezone')
        if receipt.received_bytes < 0 or receipt.received_bytes > proposal.size_bytes: raise ValueError('invalid offset')
        if receipt.status == 'completed':
            asset = db.execute('SELECT title,size_bytes,sha256,media_type FROM visual_assets WHERE id=?', (receipt.id,)).fetchone()
            # A user can remove a completed asset; receipt remains useful.
            if asset is not None and tuple(asset) != (receipt.title,receipt.size_bytes,receipt.sha256,receipt.media_type):
                raise ValueError('asset mismatch')
            if receipt.received_bytes != receipt.size_bytes or receipt.media_type is None: raise ValueError('invalid completed import')
        elif receipt.media_type is not None: raise ValueError('invalid import type')
        if receipt.status == 'receiving': active += 1
    if active > MAX_OPEN: raise ValueError('too many active imports')
