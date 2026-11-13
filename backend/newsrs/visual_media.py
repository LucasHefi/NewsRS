"""Private imported visual assets and versioned slideshow drafts."""
import asyncio
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import os
import re
import shutil
import stat
import sys
from threading import BoundedSemaphore, Lock
from typing import Literal
from urllib.parse import unquote
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path as ApiPath, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.prompts import clean_text
from newsrs.tracks import _canonical, _range

router = APIRouter(prefix='/api/v1/visual', tags=['visual'])
MAX_FILE = 1024**3
MAX_ASSETS = 50000
MAX_SCENE_ITEMS = 100
MIN_FREE = 128 * 1024**2
UPLOAD_TIMEOUT_SECONDS = 600
_upload_slots = BoundedSemaphore(2)
_cache_lock = Lock()
_verified: OrderedDict[tuple, None] = OrderedDict()


class Item(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    asset_id: str = Field(min_length=36, max_length=36)
    duration_seconds: int = Field(default=10, ge=2, le=600)
    fit: Literal['contain', 'cover'] = 'contain'
    caption: str = Field(default='', max_length=300)

    @field_validator('asset_id')
    @classmethod
    def valid_id(cls, value):
        if not _canonical(value): raise ValueError('Neplatný soubor.')
        return value

    @field_validator('caption')
    @classmethod
    def valid_caption(cls, value):
        if not value.strip(): return ''
        return clean_text(value)


class Overlay(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    asset_id: str = Field(min_length=36, max_length=36)
    x_percent: int = Field(default=75, ge=0, le=100)
    y_percent: int = Field(default=5, ge=0, le=100)
    width_percent: int = Field(default=20, ge=1, le=100)
    opacity_percent: int = Field(default=100, ge=1, le=100)

    @field_validator('asset_id')
    @classmethod
    def valid_id(cls, value):
        if not _canonical(value): raise ValueError('Neplatný soubor.')
        return value


class TextLayer(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    content: str = Field(min_length=1, max_length=300)
    x_percent: int = Field(default=5, ge=0, le=100)
    y_percent: int = Field(default=10, ge=0, le=100)
    width_percent: int = Field(default=60, ge=1, le=100)
    size_percent: int = Field(default=4, ge=1, le=12)
    opacity_percent: int = Field(default=100, ge=1, le=100)
    color: str = '#FFFFFF'
    background: Literal['none', 'dark'] = 'dark'
    alignment: Literal['left', 'center', 'right'] = 'left'

    _content = field_validator('content')(clean_text)

    @field_validator('color')
    @classmethod
    def valid_color(cls, value):
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', value):
            raise ValueError('Barva musí být ve tvaru #RRGGBB.')
        return value.upper()


class SceneInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str = Field(min_length=1, max_length=200)
    items: list[Item] = Field(default_factory=list, max_length=MAX_SCENE_ITEMS)
    overlays: list[Overlay] = Field(default_factory=list, max_length=10)
    text_layers: list[TextLayer] = Field(default_factory=list, max_length=10)
    transition: Literal['cut', 'fade'] = 'cut'
    _name = field_validator('name')(clean_text)


class SceneUpdate(SceneInput):
    expected_revision: int = Field(ge=1, le=1000000)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _directory(create: bool) -> int:
    if sys.platform == 'win32':
        raise HTTPException(501, 'Práce se soubory obrazových médií zatím není ve Windows dostupná.')
    folder = default_database_path().parent / 'visual-assets'
    try:
        if create:
            try: os.mkdir(folder, 0o700)
            except FileExistsError: pass
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise HTTPException(404, 'Složka médií není dostupná.') from None
    except OSError:
        raise HTTPException(409, 'Složku médií nelze bezpečně otevřít.') from None
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd); raise HTTPException(409, 'Složka médií není soukromá.')
    return fd


def _windows_media_enabled():
    return sys.platform == 'win32'


@router.get('/capabilities')
def visual_capabilities(windows_enabled: bool = Depends(_windows_media_enabled)):
    return {'media_files_available': sys.platform != 'win32' or windows_enabled}


def _title(request: Request) -> str:
    raw = request.headers.get('x-newsrs-title', '')
    if len(raw) > 2400:
        raise HTTPException(422, 'Název souboru je příliš dlouhý.')
    try:
        value = unquote(raw, encoding='utf-8', errors='strict').strip()
        if not value or len(value) > 200 or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise ValueError
        return value
    except (ValueError, UnicodeError):
        raise HTTPException(422, 'Zadejte platný název souboru.') from None


def _media_type(header: bytes) -> str | None:
    if header.startswith(b'\x89PNG\r\n\x1a\n'): return 'image/png'
    if header.startswith(b'\xff\xd8\xff'): return 'image/jpeg'
    if len(header) >= 12 and header[:4] == b'RIFF' and header[8:12] == b'WEBP': return 'image/webp'
    if len(header) >= 12 and header[4:8] == b'ftyp': return 'video/mp4'
    if header.startswith(b'\x1a\x45\xdf\xa3'): return 'video/webm'
    return None


def _work(fd: int, function, *args):
    try: return function(fd, *args)
    finally: os.close(fd)


def _write_all(fd: int, chunk: bytes):
    view = memoryview(chunk)
    while view:
        written = os.write(fd, view)
        if written <= 0: raise OSError('write failed')
        view = view[written:]


async def _disk_work(fd: int, function, *args):
    # A worker owns a duplicated descriptor. If the request is cancelled the
    # temporary inode can be unlinked safely while the worker finishes.
    duplicate = os.dup(fd)
    task = asyncio.create_task(asyncio.to_thread(_work, duplicate, function, *args))
    return await asyncio.shield(task)


async def _disk_work_wait(fd: int, function, *args):
    """Keep the handle open until its worker exits, even after cancellation."""
    task = asyncio.create_task(asyncio.to_thread(function, fd, *args))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():
                raise
            cancelled = True
        except Exception:
            if cancelled:
                raise asyncio.CancelledError from None
            raise
    if cancelled:
        raise asyncio.CancelledError
    return result


def _space(directory_fd: int, needed: int = 0):
    info = os.fstatvfs(directory_fd)
    if info.f_bavail * info.f_frsize < MIN_FREE + needed:
        raise HTTPException(507, 'Pro import není dost volného místa.')


def _view_asset(row):
    return {'id': row['id'], 'title': row['title'], 'media_type': row['media_type'],
            'size_bytes': row['size_bytes'], 'created_at': row['created_at']}


@contextmanager
def _windows_media_directory(root, *, create=False):
    """Hold the full path and private media directory for an internal operation."""
    from newsrs.windows_files import create_private_directory, hold_directory, hold_directory_tree, require_private_directory_acl
    if not root.is_absolute() or not root.anchor:
        raise OSError('An absolute media data path is required')
    anchor = type(root)(root.anchor)
    folder = root / 'visual-assets'
    with hold_directory_tree(anchor, root):
        if create:
            try: create_private_directory(folder)
            except FileExistsError: pass
        with hold_directory(folder):
            require_private_directory_acl(folder)
            yield folder


@router.get('/assets')
def list_assets(limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000),
                session: Session = Depends(session_for_request)):
    rows = session.execute(text('SELECT id,title,media_type,size_bytes,created_at FROM visual_assets ORDER BY created_at DESC,id LIMIT :limit OFFSET :offset'), {'limit': limit, 'offset': offset}).mappings()
    return [_view_asset(row) for row in rows]


@router.delete('/assets/{asset_id}')
def delete_asset(asset_id: str, session: Session = Depends(session_for_request), windows_enabled: bool = Depends(_windows_media_enabled)):
    if not _canonical(asset_id): raise HTTPException(404, 'Soubor nebyl nalezen.')
    if sys.platform == 'win32' and windows_enabled:
        try: return _delete_windows_asset(asset_id, session)
        except OSError: raise HTTPException(409, 'Soubor nelze bezpečně odstranit.') from None
    directory_fd = _directory(False)
    try:
        # Scene writes take the same write lock, so a concurrent save cannot
        # acquire a reference between this check and the deletion.
        session.execute(text('BEGIN IMMEDIATE'))
        if session.execute(text('SELECT 1 FROM visual_assets WHERE id=:id'), {'id': asset_id}).first() is None:
            raise HTTPException(404, 'Soubor nebyl nalezen.')
        used = session.execute(text('''SELECT 1 FROM visual_scene_items WHERE asset_id=:id
            UNION ALL SELECT 1 FROM visual_scene_overlays WHERE asset_id=:id LIMIT 1'''), {'id': asset_id}).first()
        if used:
            raise HTTPException(409, 'Médium je použito v uložené scéně nebo její historii a nelze je odstranit.')
        try:
            info = os.stat(asset_id + '.bin', dir_fd=directory_fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise HTTPException(409, 'Soubor nelze bezpečně odstranit.')
        except FileNotFoundError:
            raise HTTPException(409, 'Soubor na disku chybí; záznam zůstal zachován.') from None
        except OSError:
            raise HTTPException(409, 'Soubor nelze bezpečně odstranit.') from None
        session.execute(text('DELETE FROM visual_assets WHERE id=:id'), {'id': asset_id})
        session.commit()
        # A failure after commit must not delete any still-referenced data. A
        # leftover unreferenced file is safer and is explicitly reported.
        try:
            os.unlink(asset_id + '.bin', dir_fd=directory_fd)
        except OSError:
            return {'file_removed': False, 'directory_synced': False, 'id': asset_id}
        try:
            os.fsync(directory_fd)
        except OSError:
            return {'file_removed': True, 'directory_synced': False, 'id': asset_id}
        return {'file_removed': True, 'directory_synced': True, 'id': asset_id}
    finally:
        os.close(directory_fd)


def _delete_windows_asset(asset_id: str, session: Session):
    """Delete a Windows asset using a verified open handle."""
    if sys.platform != 'win32': raise OSError('Windows asset deletion is unavailable')
    if not _canonical(asset_id): raise HTTPException(404, 'Soubor nebyl nalezen.')
    from newsrs.windows_files import delete_open_file_on_close, flush_directory, open_existing_regular_file
    root = default_database_path().parent.absolute()
    folder = root / 'visual-assets'
    with _windows_media_directory(root):
        session.execute(text('BEGIN IMMEDIATE'))
        if session.execute(text('SELECT 1 FROM visual_assets WHERE id=:id'), {'id': asset_id}).first() is None:
            raise HTTPException(404, 'Soubor nebyl nalezen.')
        used = session.execute(text('''SELECT 1 FROM visual_scene_items WHERE asset_id=:id
            UNION ALL SELECT 1 FROM visual_scene_overlays WHERE asset_id=:id LIMIT 1'''), {'id': asset_id}).first()
        if used:
            raise HTTPException(409, 'Médium je použito v uložené scéně nebo její historii a nelze je odstranit.')
        try:
            fd = open_existing_regular_file(folder / (asset_id + '.bin'), for_delete=True)
        except OSError:
            raise HTTPException(409, 'Soubor nelze bezpečně odstranit; záznam zůstal zachován.') from None
        try:
            session.execute(text('DELETE FROM visual_assets WHERE id=:id'), {'id': asset_id})
            session.commit()
            try:
                delete_open_file_on_close(fd)
            except OSError:
                return {'file_removed': False, 'directory_synced': False, 'id': asset_id}
        finally:
            os.close(fd)
        try:
            flush_directory(folder)
        except OSError:
            return {'file_removed': True, 'directory_synced': False, 'id': asset_id}
        return {'file_removed': True, 'directory_synced': True, 'id': asset_id}


@router.post('/assets', status_code=201)
async def import_asset(request: Request, session: Session = Depends(session_for_request), windows_enabled: bool = Depends(_windows_media_enabled)):
    title = _title(request)
    length = request.headers.get('content-length')
    expected_length = None
    if length is not None:
        try:
            expected_length = int(length)
            if not 0 < expected_length <= MAX_FILE: raise ValueError
        except ValueError:
            raise HTTPException(413, 'Soubor je prázdný nebo přesahuje 1 GiB.') from None
    if not _upload_slots.acquire(blocking=False):
        raise HTTPException(429, 'Probíhají již dva importy. Zkuste to po jejich dokončení.')
    try:
        if sys.platform == 'win32' and windows_enabled:
            try: return await _import_windows_asset(request, session)
            except OSError: raise HTTPException(409, 'Soubor se nepodařilo bezpečně uložit.') from None
        directory_fd = _directory(True)
        temporary = '.' + str(uuid4()) + '.partial'; identifier = str(uuid4()); final = identifier + '.bin'
        fd = None; published = False; transaction_started = False
        try:
            _space(directory_fd, expected_length or 0)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory_fd)
            digest = sha256(); size = 0; head = b''; last_space_check = 0
            try:
                async with asyncio.timeout(UPLOAD_TIMEOUT_SECONDS):
                    async for chunk in request.stream():
                        if not chunk: continue
                        for offset in range(0, len(chunk), 1024 * 1024):
                            block = chunk[offset:offset + 1024 * 1024]
                            size += len(block)
                            if size > MAX_FILE: raise HTTPException(413, 'Soubor přesahuje 1 GiB.')
                            if len(head) < 16: head += block[:16 - len(head)]
                            digest.update(block)
                            await _disk_work(fd, _write_all, block)
                            if size - last_space_check >= 4 * 1024**2:
                                _space(directory_fd); last_space_check = size
            except TimeoutError:
                raise HTTPException(408, 'Import trval příliš dlouho; zkuste jej znovu.') from None
            if not size: raise HTTPException(422, 'Soubor je prázdný.')
            if expected_length is not None and size != expected_length:
                raise HTTPException(400, 'Soubor není úplný.')
            media_type = _media_type(head)
            if media_type is None: raise HTTPException(415, 'Podporovány jsou PNG, JPEG, WebP, MP4 a WebM.')
            await _disk_work(fd, os.fsync)
            os.close(fd); fd = None
            os.link(temporary, final, src_dir_fd=directory_fd, dst_dir_fd=directory_fd, follow_symlinks=False)
            published = True
            os.unlink(temporary, dir_fd=directory_fd)
            os.fsync(directory_fd)
            transaction_started = True
            session.execute(text('BEGIN IMMEDIATE'))
            if session.execute(text('SELECT count(*) FROM visual_assets')).scalar_one() >= MAX_ASSETS:
                raise HTTPException(409, 'Knihovna dosáhla limitu souborů.')
            created = _now()
            session.execute(text('INSERT INTO visual_assets (id,title,media_type,size_bytes,sha256,created_at) VALUES (:id,:title,:type,:size,:digest,:created)'),
                {'id': identifier, 'title': title, 'type': media_type, 'size': size, 'digest': digest.hexdigest(), 'created': created})
            session.commit()
            return {'id': identifier, 'title': title, 'media_type': media_type, 'size_bytes': size, 'created_at': created}
        except OSError:
            raise HTTPException(409, 'Soubor se nepodařilo bezpečně uložit.') from None
        finally:
            try:
                if fd is not None: os.close(fd)
                try: os.unlink(temporary, dir_fd=directory_fd)
                except FileNotFoundError: pass
                # Once a database transaction starts, a commit error may be
                # ambiguous. Retain an orphan rather than delete referenced data.
                if published and not transaction_started:
                    try: os.unlink(final, dir_fd=directory_fd)
                    except FileNotFoundError: pass
            finally:
                os.close(directory_fd)
    finally:
        _upload_slots.release()


async def _import_windows_asset(request: Request, session: Session):
    """Import a Windows asset into a protected media directory."""
    if sys.platform != 'win32':
        raise OSError('Windows asset import is unavailable')
    from newsrs.windows_files import create_new_regular_file, flush_directory
    title = _title(request)
    length = request.headers.get('content-length')
    try:
        expected = None if length is None else int(length)
        if expected is not None and not 0 < expected <= MAX_FILE: raise ValueError
    except ValueError:
        raise HTTPException(413, 'Soubor je prázdný nebo přesahuje 1 GiB.') from None
    root = default_database_path().parent.absolute()
    folder = root / 'visual-assets'
    temporary = folder / ('.' + str(uuid4()) + '.partial')
    identifier = str(uuid4())
    final = folder / (identifier + '.bin')
    with _windows_media_directory(root, create=True):
        fd = None
        created_temporary = published = transaction_started = False
        try:
            if shutil.disk_usage(folder).free < MIN_FREE + (expected or 0):
                raise HTTPException(507, 'Pro import není dost volného místa.')
            fd = create_new_regular_file(temporary)
            created_temporary = True
            digest = sha256(); size = 0; head = b''; checked = 0
            try:
                async with asyncio.timeout(UPLOAD_TIMEOUT_SECONDS):
                    async for chunk in request.stream():
                        for offset in range(0, len(chunk), 1024 * 1024):
                            block = chunk[offset:offset + 1024 * 1024]
                            size += len(block)
                            if size > MAX_FILE: raise HTTPException(413, 'Soubor přesahuje 1 GiB.')
                            if len(head) < 16: head += block[:16 - len(head)]
                            digest.update(block)
                            await _disk_work_wait(fd, _write_all, block)
                            if size - checked >= 4 * 1024**2:
                                if shutil.disk_usage(folder).free < MIN_FREE:
                                    raise HTTPException(507, 'Pro import není dost volného místa.')
                                checked = size
            except TimeoutError:
                raise HTTPException(408, 'Import trval příliš dlouho; zkuste jej znovu.') from None
            if not size: raise HTTPException(422, 'Soubor je prázdný.')
            if expected is not None and size != expected: raise HTTPException(400, 'Soubor není úplný.')
            media_type = _media_type(head)
            if media_type is None: raise HTTPException(415, 'Podporovány jsou PNG, JPEG, WebP, MP4 a WebM.')
            await _disk_work_wait(fd, os.fsync)
            os.close(fd); fd = None
            os.link(temporary, final)
            published = True
            temporary.unlink(); created_temporary = False
            flush_directory(folder)
            transaction_started = True
            session.execute(text('BEGIN IMMEDIATE'))
            if session.execute(text('SELECT count(*) FROM visual_assets')).scalar_one() >= MAX_ASSETS:
                raise HTTPException(409, 'Knihovna dosáhla limitu souborů.')
            created = _now()
            session.execute(text('INSERT INTO visual_assets (id,title,media_type,size_bytes,sha256,created_at) VALUES (:id,:title,:type,:size,:digest,:created)'),
                {'id': identifier, 'title': title, 'type': media_type, 'size': size, 'digest': digest.hexdigest(), 'created': created})
            session.commit()
            return {'id': identifier, 'title': title, 'media_type': media_type, 'size_bytes': size, 'created_at': created}
        finally:
            if fd is not None: os.close(fd)
            if created_temporary:
                try: temporary.unlink()
                except FileNotFoundError: pass
            # A commit failure can be ambiguous; do not remove a file that may
            # already have acquired a durable database reference.
            if published and not transaction_started:
                try: final.unlink()
                except FileNotFoundError: pass


def _open_asset(row, *, with_signature=False):
    directory_fd = _directory(False)
    try:
        fd = os.open(row['id'] + '.bin', os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
    except FileNotFoundError:
        raise HTTPException(404, 'Soubor již není dostupný.') from None
    except OSError:
        raise HTTPException(409, 'Soubor nelze bezpečně otevřít.') from None
    finally:
        os.close(directory_fd)
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_mode & 0o077
            or before.st_nlink != 1 or before.st_size != row['size_bytes']):
            raise HTTPException(409, 'Soubor neodpovídá uloženému záznamu.')
        signature = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns, row['sha256'])
        with _cache_lock: cached = signature in _verified
        if not cached:
            digest = sha256()
            while block := os.read(fd, 1024 * 1024): digest.update(block)
            after = os.fstat(fd)
            if digest.hexdigest() != row['sha256'] or signature[:5] != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise HTTPException(409, 'Soubor se změnil nebo je poškozený.')
            with _cache_lock:
                _verified[signature] = None; _verified.move_to_end(signature)
                while len(_verified) > 128: _verified.popitem(last=False)
        return (fd, signature[:5]) if with_signature else fd
    except Exception:
        os.close(fd); raise


def _open_windows_asset(row, *, with_signature=False):
    """Open and verify a Windows asset before serving it."""
    if sys.platform != 'win32' or not _canonical(row['id']):
        raise OSError('Windows asset read is unavailable')
    from newsrs.windows_files import open_existing_regular_file
    root = default_database_path().parent.absolute()
    folder = root / 'visual-assets'
    with _windows_media_directory(root):
        fd = open_existing_regular_file(folder / (row['id'] + '.bin'))
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size != row['size_bytes']:
                raise OSError('Visual asset does not match its record')
            digest = sha256()
            while block := os.read(fd, 1024 * 1024):
                digest.update(block)
            after = os.fstat(fd)
            if (digest.hexdigest() != row['sha256'] or
                    (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
                    (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
                raise OSError('Visual asset changed or is corrupt')
            os.lseek(fd, 0, os.SEEK_SET)
            signature = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            return (fd, signature) if with_signature else fd
        except BaseException:
            os.close(fd)
            raise


class AssetResponse(StreamingResponse):
    def __init__(self, fd: int, start: int, length: int, status_code: int, headers: dict, media_type: str):
        self.fd = fd
        os.lseek(fd, start, os.SEEK_SET)
        def chunks():
            remaining = length
            while remaining:
                block = os.read(fd, min(65536, remaining))
                if not block: break
                remaining -= len(block); yield block
        super().__init__(chunks(), status_code=status_code, headers=headers, media_type=media_type)

    async def __call__(self, scope, receive, send):
        try: await super().__call__(scope, receive, send)
        finally: os.close(self.fd)


@router.get('/assets/{asset_id}/content')
def asset_content(asset_id: str, request: Request, session: Session = Depends(session_for_request), windows_enabled: bool = Depends(_windows_media_enabled)):
    if not _canonical(asset_id): raise HTTPException(404, 'Soubor nebyl nalezen.')
    row = session.execute(text('SELECT id,media_type,size_bytes,sha256 FROM visual_assets WHERE id=:id'), {'id': asset_id}).mappings().first()
    if row is None: raise HTTPException(404, 'Soubor nebyl nalezen.')
    if sys.platform == 'win32' and windows_enabled:
        try: fd = _open_windows_asset(row)
        except OSError: raise HTTPException(409, 'Soubor nelze bezpečně otevřít.') from None
    else:
        fd = _open_asset(row)
    try:
        try: start, end, status = _range(request.headers.get('range'), row['size_bytes'])
        except ValueError:
            raise HTTPException(416, 'Požadovaný rozsah není dostupný.', headers={'Content-Range': f"bytes */{row['size_bytes']}"}) from None
        headers = {'Accept-Ranges': 'bytes', 'Content-Length': str(end - start + 1), 'Cache-Control': 'no-store',
                   'X-Content-Type-Options': 'nosniff', 'Cross-Origin-Resource-Policy': 'same-origin',
                   'Content-Security-Policy': "default-src 'none'; sandbox"}
        if status == 206: headers['Content-Range'] = f"bytes {start}-{end}/{row['size_bytes']}"
        return AssetResponse(fd, start, end - start + 1, status, headers, row['media_type'])
    except Exception:
        os.close(fd); raise


def _scene(session: Session, scene_id: str, revision: int | None = None):
    if not _canonical(scene_id): raise HTTPException(404, 'Scéna nebyla nalezena.')
    head = session.execute(text('''SELECT s.id,s.created_at,s.updated_at,r.sequence,r.name,r.transition FROM visual_scenes s
        JOIN visual_scene_revisions r ON r.scene_id=s.id AND r.sequence=COALESCE(:revision,s.current_revision) WHERE s.id=:id'''),
        {'id': scene_id, 'revision': revision}).mappings().first()
    if head is None: raise HTTPException(404, 'Scéna nebyla nalezena.')
    items = session.execute(text('''SELECT i.asset_id,i.duration_seconds,i.fit,i.caption,a.title,a.media_type FROM visual_scene_items i
        JOIN visual_assets a ON a.id=i.asset_id WHERE i.scene_id=:id AND i.sequence=:sequence ORDER BY i.position'''), {'id': scene_id, 'sequence': head['sequence']}).mappings()
    overlays = session.execute(text('''SELECT o.asset_id,o.x_percent,o.y_percent,o.width_percent,o.opacity_percent,a.title,a.media_type
        FROM visual_scene_overlays o JOIN visual_assets a ON a.id=o.asset_id
        WHERE o.scene_id=:id AND o.sequence=:sequence ORDER BY o.position'''), {'id': scene_id, 'sequence': head['sequence']}).mappings()
    text_layers = session.execute(text('''SELECT content,x_percent,y_percent,width_percent,size_percent,opacity_percent,color,background,alignment
        FROM visual_scene_text_layers WHERE scene_id=:id AND sequence=:sequence ORDER BY position'''),
        {'id': scene_id, 'sequence': head['sequence']}).mappings()
    return {'id': head['id'], 'revision': head['sequence'], 'name': head['name'], 'created_at': head['created_at'],
            'updated_at': head['updated_at'], 'transition': head['transition'], 'items': [dict(item) for item in items],
            'overlays': [dict(overlay) for overlay in overlays], 'text_layers': [dict(layer) for layer in text_layers]}


def _record_scene(session: Session, scene_id: str, version: int, data: SceneInput, now: str):
    for item in data.items:
        if session.execute(text('SELECT 1 FROM visual_assets WHERE id=:id'), {'id': item.asset_id}).first() is None:
            raise HTTPException(409, 'Některý soubor v návrhu již není dostupný.')
    for overlay in data.overlays:
        media_type = session.execute(text('SELECT media_type FROM visual_assets WHERE id=:id'), {'id': overlay.asset_id}).scalar_one_or_none()
        if media_type not in ('image/png', 'image/jpeg', 'image/webp', 'video/mp4', 'video/webm'):
            raise HTTPException(409, 'Vrstva vyžaduje dostupný obrázek nebo video z knihovny.')
    session.execute(text('INSERT INTO visual_scene_revisions (scene_id,sequence,name,transition,created_at) VALUES (:id,:version,:name,:transition,:now)'),
                    {'id': scene_id, 'version': version, 'name': data.name, 'transition': data.transition, 'now': now})
    for position, item in enumerate(data.items):
        session.execute(text('''INSERT INTO visual_scene_items (scene_id,sequence,position,asset_id,duration_seconds,fit,caption)
            VALUES (:id,:version,:position,:asset,:duration,:fit,:caption)'''),
            {'id': scene_id, 'version': version, 'position': position, 'asset': item.asset_id,
             'duration': item.duration_seconds, 'fit': item.fit, 'caption': item.caption})
    for position, overlay in enumerate(data.overlays):
        session.execute(text('''INSERT INTO visual_scene_overlays (scene_id,sequence,position,asset_id,x_percent,y_percent,width_percent,opacity_percent)
            VALUES (:id,:version,:position,:asset,:x,:y,:width,:opacity)'''),
            {'id': scene_id, 'version': version, 'position': position, 'asset': overlay.asset_id,
             'x': overlay.x_percent, 'y': overlay.y_percent, 'width': overlay.width_percent, 'opacity': overlay.opacity_percent})
    for position, layer in enumerate(data.text_layers):
        session.execute(text('''INSERT INTO visual_scene_text_layers (scene_id,sequence,position,content,x_percent,y_percent,width_percent,size_percent,opacity_percent,color,background,alignment)
            VALUES (:id,:version,:position,:content,:x,:y,:width,:size,:opacity,:color,:background,:alignment)'''),
            {'id': scene_id, 'version': version, 'position': position, 'content': layer.content,
             'x': layer.x_percent, 'y': layer.y_percent, 'width': layer.width_percent, 'size': layer.size_percent,
             'opacity': layer.opacity_percent, 'color': layer.color, 'background': layer.background, 'alignment': layer.alignment})


@router.get('/scenes')
def list_scenes(limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000),
                q: str = Query(default='', max_length=200),
                session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN'))
    ids = session.execute(text('''SELECT s.id FROM visual_scenes s
        JOIN visual_scene_revisions r ON r.scene_id=s.id AND r.sequence=s.current_revision
        WHERE instr(r.name, :query) > 0
        ORDER BY s.updated_at DESC,s.id LIMIT :limit OFFSET :offset'''),
        {'limit': limit, 'offset': offset, 'query': q}).scalars().all()
    return [_scene(session, scene_id) for scene_id in ids]


@router.post('/scenes', status_code=201)
def create_scene(data: SceneInput, scene_id: str | None = Query(default=None), session: Session = Depends(session_for_request)):
    return _create_scene(data, scene_id, session)


def _create_scene(data: SceneInput, scene_id: str | None, session: Session, *, agent: bool = False):
    if scene_id is not None and not _canonical(scene_id):
        raise HTTPException(422, 'Neplatný identifikátor scény.')
    session.execute(text('BEGIN IMMEDIATE'))
    if agent:
        from newsrs.agent_scene_library import require_direct
        require_direct(session)
    result = _create_scene_locked(data, scene_id, session, agent=agent)
    session.commit(); return result


def _create_scene_locked(data: SceneInput, scene_id: str | None, session: Session, *, agent: bool = False):
    scene_id = scene_id or str(uuid4()); now = _now()
    if session.execute(text('SELECT 1 FROM visual_scenes WHERE id=:id'), {'id': scene_id}).first():
        raise HTTPException(409, 'Identifikátor scény je již použitý.')
    session.execute(text('INSERT INTO visual_scenes (id,current_revision,created_at,updated_at) VALUES (:id,1,:now,:now)'), {'id': scene_id, 'now': now})
    _record_scene(session, scene_id, 1, data, now)
    if agent:
        session.execute(text('INSERT INTO visual_scene_agent_revisions (scene_id,sequence) VALUES (:id,1)'), {'id': scene_id})
    return _scene(session, scene_id)


@router.get('/scenes/{scene_id}')
def read_scene(scene_id: str, response: Response, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN'))
    response.headers['Cache-Control'] = 'no-store'
    return _scene(session, scene_id)


@router.put('/scenes/{scene_id}')
def update_scene(scene_id: str, data: SceneUpdate, session: Session = Depends(session_for_request)):
    return _update_scene(scene_id, data, session)


def _update_scene(scene_id: str, data: SceneUpdate, session: Session, *, agent: bool = False):
    session.execute(text('BEGIN IMMEDIATE'))
    if agent:
        from newsrs.agent_scene_library import require_direct
        require_direct(session)
    result = _update_scene_locked(scene_id, data, session, agent=agent)
    session.commit(); return result


def _update_scene_locked(scene_id: str, data: SceneUpdate, session: Session, *, agent: bool = False):
    previous = _scene(session, scene_id)
    if previous['revision'] != data.expected_revision:
        raise HTTPException(409, 'Scéna byla změněna. Načtěte aktuální verzi.')
    # Clients predating image overlays did not send this field. Preserve the
    # current layers unless the caller explicitly supplies a replacement list.
    if 'overlays' not in data.model_fields_set:
        keys = ('asset_id', 'x_percent', 'y_percent', 'width_percent', 'opacity_percent')
        data = data.model_copy(update={'overlays': [Overlay.model_validate({key: layer[key] for key in keys}) for layer in previous['overlays']]})
    if 'text_layers' not in data.model_fields_set:
        data = data.model_copy(update={'text_layers': [TextLayer.model_validate(layer) for layer in previous['text_layers']]})
    version = data.expected_revision + 1; now = _now()
    _record_scene(session, scene_id, version, data, now)
    if agent:
        session.execute(text('INSERT INTO visual_scene_agent_revisions (scene_id,sequence) VALUES (:id,:version)'), {'id': scene_id, 'version': version})
    session.execute(text('UPDATE visual_scenes SET current_revision=:version,updated_at=:now WHERE id=:id'), {'id': scene_id, 'version': version, 'now': now})
    return _scene(session, scene_id)


@router.get('/scenes/{scene_id}/history')
def scene_history(scene_id: str, session: Session = Depends(session_for_request),
                  limit: int = Query(default=200, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000)):
    session.execute(text('BEGIN')); _scene(session, scene_id)
    rows = session.execute(text('''SELECT r.sequence,r.name,r.created_at,
        CASE WHEN a.scene_id IS NULL THEN 'unknown' ELSE 'agent' END AS origin
        FROM visual_scene_revisions r LEFT JOIN visual_scene_agent_revisions a ON a.scene_id=r.scene_id AND a.sequence=r.sequence
        WHERE r.scene_id=:id ORDER BY r.sequence DESC LIMIT :limit OFFSET :offset'''),
        {'id': scene_id, 'limit': limit, 'offset': offset}).mappings()
    return [dict(row) for row in rows]


def _scene_revision_detail(session: Session, scene_id: str, revision: int):
    scene = _scene(session, scene_id, revision)
    provenance = session.execute(text('''SELECT r.created_at,
        CASE WHEN a.scene_id IS NULL THEN 'unknown' ELSE 'agent' END AS origin
        FROM visual_scene_revisions r LEFT JOIN visual_scene_agent_revisions a
        ON a.scene_id=r.scene_id AND a.sequence=r.sequence WHERE r.scene_id=:id AND r.sequence=:revision'''),
        {'id': scene_id, 'revision': revision}).mappings().one()
    return {**scene, 'revision_created_at': provenance['created_at'], 'origin': provenance['origin']}


@router.get('/scenes/{scene_id}/revisions/{revision}')
def scene_revision(scene_id: str, response: Response, revision: int = ApiPath(ge=1, le=1000001),
                   session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN'))
    return _scene_revision_detail(session, scene_id, revision)
