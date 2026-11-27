"""Explicit, read-only export of unregistered, potentially orphaned WAV files.

A matching filename is not proof of provenance or approval. Nothing here
changes a job, adds an artifact, deletes a file or starts a worker.
"""
from hashlib import sha256
import ipaddress
import os
import re
import stat
import sys
import tempfile
from threading import BoundedSemaphore

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.music_encoding import MEDIA_TYPE, audio_name, decode_flac
from newsrs.models import GenerationJob, LyricRevision, MusicArtifact
from newsrs.tracks import FdResponse, _canonical
from newsrs.yue_worker import MAX_WAV_BYTES, WorkerError, inspect_wav_fd

router = APIRouter(prefix='/api/v1/music/recovery', tags=['music'])
TERMINAL = ('failed', 'interrupted', 'cancelled')
SCAN_LIMIT = 100
PARTIAL_SCAN_LIMIT = 10000
PARTIAL_RESULT_LIMIT = 25
MAX_PARTIAL_EXPORT_BYTES = 128 * 1024 * 1024
_verify_slots = BoundedSemaphore(2)


class _RecoveryFdResponse(FdResponse):
    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            _verify_slots.release()


def _folder() -> int | None:
    if not all(hasattr(os, name) for name in ('getuid', 'O_DIRECTORY', 'O_NOFOLLOW', 'O_NONBLOCK')):
        raise HTTPException(503, 'Ruční kontrola výsledků není na tomto systému dostupná.')
    try:
        fd = os.open(default_database_path().parent / 'music-artifacts', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        raise HTTPException(409, 'Složku výsledků nelze bezpečně otevřít.') from None
    try:
        info = os.fstat(fd)
    except OSError:
        os.close(fd)
        raise HTTPException(409, 'Složku výsledků nelze bezpečně ověřit.') from None
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        raise HTTPException(409, 'Složka výsledků není bezpečně dostupná.')
    return fd


def _safe_file(info) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
            and info.st_nlink in (1, 2) and 44 <= info.st_size <= MAX_WAV_BYTES)


def _safe_links(folder: int, job_id: str, info) -> bool:
    if not _safe_file(info):
        return False
    if info.st_nlink == 1:
        return True
    # Publication briefly has two links to the same inode. Accept exactly
    # that pattern only, and bound the directory work on unusual libraries.
    prefix = f'.{job_id}.'
    scan_fd = None
    try:
        scan_fd = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
        with os.scandir(scan_fd) as entries:
            for index, entry in enumerate(entries):
                if index >= 10000:
                    return False
                if not entry.name.startswith(prefix) or not entry.name.endswith('.partial'):
                    continue
                token = entry.name[len(prefix):-len('.partial')]
                if not _canonical(token):
                    continue
                other = os.stat(entry.name, dir_fd=folder, follow_symlinks=False)
                if stat.S_ISREG(other.st_mode) and (other.st_dev, other.st_ino, other.st_nlink) == (info.st_dev, info.st_ino, 2):
                    return True
    except OSError:
        return False
    finally:
        if scan_fd is not None:
            os.close(scan_fd)
    return False


def _candidate(session: Session, job_id: str):
    if not _canonical(job_id):
        raise HTTPException(404, 'Výsledek nebyl nalezen.')
    job = session.get(GenerationJob, job_id)
    if (job is None or job.status not in TERMINAL
            or session.scalar(select(MusicArtifact.id).where(MusicArtifact.job_id == job_id).limit(1)) is not None):
        raise HTTPException(404, 'Výsledek není dostupný k ruční kontrole.')
    return job


def _verified_size(fd: int, encoding: str) -> int:
    try:
        if encoding == 'flac':
            decode_flac(fd, None)
            return os.fstat(fd).st_size
        return inspect_wav_fd(fd)['bytes']
    except (WorkerError, OSError, OverflowError, ValueError):
        raise HTTPException(409, 'Zvukový soubor není úplný nebo má nepodporovaný formát.') from None


def _partials(folder: int, job_id: str):
    """Return bounded opaque identifiers; never expose filename lease tokens."""
    prefix = f'.{job_id}.'
    found = []
    scan_fd = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
    try:
        with os.scandir(scan_fd) as entries:
            for index, entry in enumerate(entries):
                if index >= PARTIAL_SCAN_LIMIT:
                    raise HTTPException(409, 'Složka obsahuje příliš mnoho položek pro bezpečnou kontrolu.')
                if not entry.name.startswith(prefix) or not entry.name.endswith('.partial'):
                    continue
                token = entry.name[len(prefix):-len('.partial')]
                if not _canonical(token):
                    continue
                identifier = sha256(entry.name.encode('ascii')).hexdigest()
                try:
                    info = os.stat(entry.name, dir_fd=folder, follow_symlinks=False)
                    state = 'candidate' if _safe_file(info) and info.st_nlink == 1 and info.st_size <= MAX_PARTIAL_EXPORT_BYTES else 'needs_review'
                except OSError:
                    state = 'needs_review'
                found.append((identifier, entry.name, state))
    finally:
        os.close(scan_fd)
    found.sort(key=lambda value: value[0])
    return found


@router.get('/unregistered/{job_id}/partials')
def list_partials(job_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN'))
    _candidate(session, job_id)
    session.rollback()
    folder = _folder()
    if folder is None:
        return {'items': [], 'truncated': False}
    try:
        found = _partials(folder, job_id)
    except OSError:
        raise HTTPException(409, 'Nedokončené soubory nelze bezpečně zkontrolovat.') from None
    finally:
        os.close(folder)
    session.execute(text('BEGIN'))
    _candidate(session, job_id)
    session.rollback()
    return {'items': [{'id': item[0], 'file_state': item[2]} for item in found[:PARTIAL_RESULT_LIMIT]],
            'truncated': len(found) > PARTIAL_RESULT_LIMIT}


@router.get('/unregistered/{job_id}/partials/{candidate_id}/download')
def download_partial(job_id: str, candidate_id: str, request: Request, session: Session = Depends(session_for_request)):
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError:
        peer = None
    if peer is None or not peer.is_loopback:
        raise HTTPException(403, 'Výsledek lze stáhnout pouze místně.')
    if not re.fullmatch('[0-9a-f]{64}', candidate_id):
        raise HTTPException(404, 'Výsledek nebyl nalezen.')
    if not _verify_slots.acquire(blocking=False):
        raise HTTPException(429, 'Probíhá již kontrola dvou souborů.')
    fd = output_fd = None
    transferred = False
    try:
        session.execute(text('BEGIN'))
        encoding = _candidate(session, job_id).audio_format
        session.rollback()
        folder = _folder()
        if folder is None:
            raise HTTPException(404, 'Soubor již není dostupný.')
        try:
            matches = [item for item in _partials(folder, job_id) if item[0] == candidate_id]
            if len(matches) != 1:
                raise HTTPException(404, 'Soubor již není dostupný.')
            if matches[0][2] != 'candidate':
                raise HTTPException(409, 'Soubor vyžaduje ruční kontrolu.')
            name = matches[0][1]
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            before = os.fstat(fd)
            if not _safe_file(before) or before.st_nlink != 1 or before.st_size > MAX_PARTIAL_EXPORT_BYTES:
                raise HTTPException(409, 'Soubor vyžaduje ruční kontrolu.')
            verified_size = _verified_size(fd, encoding)
            os.lseek(fd, 0, os.SEEK_SET)
            digest = sha256(); remaining = before.st_size
            with tempfile.TemporaryFile(mode='w+b') as copy:
                while remaining:
                    block = os.read(fd, min(1024 * 1024, remaining))
                    if not block:
                        raise HTTPException(409, 'Soubor je neúplný.')
                    copy.write(block); digest.update(block); remaining -= len(block)
                copy.flush()
                after = os.fstat(fd)
                current = os.stat(name, dir_fd=folder, follow_symlinks=False)
                signature = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink)
                if (signature(before) != signature(after) or signature(current) != signature(after)
                        or not _safe_file(after) or after.st_nlink != 1 or after.st_size > MAX_PARTIAL_EXPORT_BYTES or verified_size != after.st_size):
                    raise HTTPException(409, 'Soubor se během kontroly změnil.')
                session.execute(text('BEGIN')); _candidate(session, job_id); session.rollback()
                output_fd = os.dup(copy.fileno())
            headers = {'Content-Length': str(after.st_size), 'Cache-Control': 'no-store',
                       'Content-Disposition': f'attachment; filename="newsrs-neovereno-{audio_name(job_id, encoding)}"',
                       'X-Content-Type-Options': 'nosniff', 'Cross-Origin-Resource-Policy': 'same-origin',
                       'Content-Security-Policy': "default-src 'none'; sandbox", 'ETag': f'"{digest.hexdigest()}"'}
            result = _RecoveryFdResponse(output_fd, 0, after.st_size, status_code=200, headers=headers, media_type=MEDIA_TYPE[encoding])
            output_fd = None
            transferred = True
            return result
        finally:
            os.close(folder)
    except OSError:
        raise HTTPException(409, 'Soubor se nepodařilo bezpečně přečíst.') from None
    finally:
        if fd is not None: os.close(fd)
        if output_fd is not None: os.close(output_fd)
        if not transferred: _verify_slots.release()


@router.get('/unregistered')
def list_unregistered(response: Response, offset: int = Query(default=0, ge=0, le=1000000), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN'))
    rows = session.execute(select(GenerationJob, LyricRevision.title)
        .join(LyricRevision, LyricRevision.id == GenerationJob.lyric_revision_id)
        .outerjoin(MusicArtifact, MusicArtifact.job_id == GenerationJob.id)
        .where(GenerationJob.status.in_(TERMINAL), MusicArtifact.id.is_(None))
        .order_by(GenerationJob.created_at.desc(), GenerationJob.id.desc()).offset(offset).limit(SCAN_LIMIT + 1)).all()
    folder = _folder(); results = []
    try:
        for job, title in rows[:SCAN_LIMIT]:
            if not _canonical(job.id):
                continue
            if folder is None:
                results.append({'job_id': job.id, 'title': title, 'status': job.status, 'file_state': 'no_final'})
                continue
            try:
                info = os.stat(audio_name(job.id, job.audio_format), dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                results.append({'job_id': job.id, 'title': title, 'status': job.status, 'file_state': 'no_final'})
                continue
            except OSError:
                results.append({'job_id': job.id, 'title': title, 'status': job.status, 'file_state': 'needs_review'})
                continue
            results.append({'job_id': job.id, 'title': title, 'status': job.status,
                            'file_state': 'candidate' if _safe_links(folder, job.id, info) else 'needs_review'})
    finally:
        if folder is not None:
            os.close(folder)
    more = len(rows) > SCAN_LIMIT
    truncated = more and offset + SCAN_LIMIT > 1000000
    return {'items': results, 'scanned': min(len(rows), SCAN_LIMIT), 'offset': offset,
            'next_offset': offset + SCAN_LIMIT if more and not truncated else None, 'truncated': truncated}


@router.get('/unregistered/{job_id}/download')
def download_unregistered(job_id: str, request: Request, session: Session = Depends(session_for_request)):
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError:
        peer = None
    if peer is None or not peer.is_loopback:
        raise HTTPException(403, 'Výsledek lze stáhnout pouze místně.')
    if not _verify_slots.acquire(blocking=False):
        raise HTTPException(429, 'Probíhá již kontrola dvou souborů.')
    fd = output_fd = None
    transferred = False
    try:
        session.execute(text('BEGIN'))
        encoding = _candidate(session, job_id).audio_format
        session.rollback()
        folder = _folder()
        if folder is None:
            raise HTTPException(404, 'Soubor již není dostupný.')
        try:
            fd = os.open(audio_name(job_id, encoding), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            before = os.fstat(fd)
            if not _safe_links(folder, job_id, before):
                raise HTTPException(409, 'Soubor vyžaduje ruční kontrolu.')
        except FileNotFoundError:
            raise HTTPException(404, 'Soubor již není dostupný.') from None
        except OSError:
            raise HTTPException(409, 'Soubor nelze bezpečně otevřít.') from None
        finally:
            os.close(folder)
        verified_size = _verified_size(fd, encoding)
        os.lseek(fd, 0, os.SEEK_SET)
        digest = sha256(); remaining = before.st_size
        with tempfile.TemporaryFile(mode='w+b') as copy:
            while remaining:
                block = os.read(fd, min(1024 * 1024, remaining))
                if not block:
                    raise HTTPException(409, 'Soubor je neúplný.')
                copy.write(block); digest.update(block); remaining -= len(block)
            copy.flush()
            output_fd = os.dup(copy.fileno())
        after = os.fstat(fd)
        signature = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink)
        if signature(before) != signature(after) or not _safe_file(after) or verified_size != after.st_size:
            raise HTTPException(409, 'Soubor se během kontroly změnil.')
        folder = _folder()
        if folder is None:
            raise HTTPException(409, 'Složka výsledků již není dostupná.')
        try:
            current = os.stat(audio_name(job_id, encoding), dir_fd=folder, follow_symlinks=False)
            if signature(current) != signature(after) or not _safe_links(folder, job_id, current):
                raise HTTPException(409, 'Soubor se během kontroly změnil.')
        finally:
            os.close(folder)
        session.execute(text('BEGIN'))
        _candidate(session, job_id)
        session.rollback()
        headers = {'Content-Length': str(after.st_size), 'Cache-Control': 'no-store',
                   'Content-Disposition': f'attachment; filename="newsrs-neovereno-{audio_name(job_id, encoding)}"',
                   'X-Content-Type-Options': 'nosniff', 'Cross-Origin-Resource-Policy': 'same-origin',
                   'Content-Security-Policy': "default-src 'none'; sandbox", 'ETag': f'"{digest.hexdigest()}"'}
        response = _RecoveryFdResponse(output_fd, 0, after.st_size, status_code=200, headers=headers, media_type=MEDIA_TYPE[encoding])
        output_fd = None
        transferred = True
        return response
    except OSError:
        raise HTTPException(409, 'Soubor se nepodařilo bezpečně přečíst.') from None
    finally:
        if fd is not None:
            os.close(fd)
        if output_fd is not None:
            os.close(output_fd)
        if not transferred:
            _verify_slots.release()


def _completed_publication_links(session: Session, folder: int):
    """Find only the second link to a registered successful artifact."""
    candidates = []
    scan_fd = os.open('.', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
    try:
        with os.scandir(scan_fd) as entries:
            for index, entry in enumerate(entries):
                if index >= PARTIAL_SCAN_LIMIT:
                    raise HTTPException(409, 'Složka obsahuje příliš mnoho položek pro bezpečnou kontrolu.')
                match = re.fullmatch(r'\.([0-9a-f-]{36})\.([0-9a-f-]{36})\.partial', entry.name, re.ASCII)
                if not match or not _canonical(match[1]) or not _canonical(match[2]):
                    continue
                job = session.get(GenerationJob, match[1])
                artifact = session.get(MusicArtifact, match[1])
                if (job is None or job.status != 'succeeded' or job.result_id != match[1]
                        or artifact is None or artifact.job_id != match[1]):
                    continue
                try:
                    partial = os.stat(entry.name, dir_fd=folder, follow_symlinks=False)
                    final = os.stat(audio_name(artifact.id, artifact.audio_format), dir_fd=folder, follow_symlinks=False)
                except OSError:
                    continue
                if (not _safe_file(partial) or not _safe_file(final) or partial.st_nlink != 2 or final.st_nlink != 2
                        or partial.st_size != artifact.size_bytes
                        or (partial.st_dev, partial.st_ino) != (final.st_dev, final.st_ino)):
                    continue
                candidates.append((entry.name, match[1], partial.st_dev, partial.st_ino, artifact.audio_format))
                if len(candidates) > PARTIAL_RESULT_LIMIT:
                    break
    finally:
        os.close(scan_fd)
    return candidates


def _completed_cleanup(request: Request, remove: bool):
    from newsrs.obs_video_apply import _local
    from newsrs.music_lock import quiet_music
    from newsrs.local_ui_error import LocalUIError
    from newsrs.db import create_sqlite_engine
    _local(request)
    root = default_database_path().parent
    if not sys.platform.startswith('linux'):
        raise HTTPException(503, 'Kontrola pracovních odkazů je dostupná pouze na Linuxu.')
    try:
        with quiet_music(root):
            folder = _folder()
            if folder is None:
                return {'count': 0, 'truncated': False}
            try:
                engine = create_sqlite_engine(default_database_path())
                try:
                    with Session(engine) as session:
                        session.execute(text('BEGIN'))
                        candidates = _completed_publication_links(session, folder)
                        if remove:
                            for name, job_id, dev, ino, encoding in candidates[:PARTIAL_RESULT_LIMIT]:
                                partial = os.stat(name, dir_fd=folder, follow_symlinks=False)
                                final = os.stat(audio_name(job_id, encoding), dir_fd=folder, follow_symlinks=False)
                                if (not _safe_file(partial) or not _safe_file(final) or partial.st_nlink != 2
                                        or final.st_nlink != 2 or (partial.st_dev, partial.st_ino) != (dev, ino)
                                        or (final.st_dev, final.st_ino) != (dev, ino)):
                                    raise HTTPException(409, 'Stav souborů se změnil; kontrolu opakujte.')
                                os.unlink(name, dir_fd=folder)
                            os.fsync(folder)
                        session.rollback()
                finally:
                    engine.dispose()
            finally:
                os.close(folder)
    except LocalUIError as error:
        raise HTTPException(409, str(error)) from None
    except OSError:
        raise HTTPException(409, 'Kontrolu nebo úklid nelze potvrdit. Zkontrolujte stav znovu.') from None
    return {'count': min(len(candidates), PARTIAL_RESULT_LIMIT), 'truncated': len(candidates) > PARTIAL_RESULT_LIMIT}


@router.get('/completed-work-links')
def inspect_completed_work_links(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return _completed_cleanup(request, False)


@router.post('/completed-work-links/cleanup')
def clean_completed_work_links(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return _completed_cleanup(request, True)
