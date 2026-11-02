"""Explicit, read-only export of unregistered, potentially orphaned WAV files.

A matching filename is not proof of provenance or approval. Nothing here
changes a job, adds an artifact, deletes a file or starts a worker.
"""
from hashlib import sha256
import ipaddress
import os
import stat
from threading import BoundedSemaphore

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.models import GenerationJob, LyricRevision, MusicArtifact
from newsrs.tracks import FdResponse, _canonical
from newsrs.yue_worker import MAX_WAV_BYTES, WorkerError, inspect_wav_fd

router = APIRouter(prefix='/api/v1/music/recovery', tags=['music'])
TERMINAL = ('failed', 'interrupted', 'cancelled')
SCAN_LIMIT = 100
_verify_slots = BoundedSemaphore(2)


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
        if folder is not None:
            for job, title in rows[:SCAN_LIMIT]:
                if not _canonical(job.id):
                    continue
                try:
                    info = os.stat(f'{job.id}.wav', dir_fd=folder, follow_symlinks=False)
                except FileNotFoundError:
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
    fd = None
    try:
        session.execute(text('BEGIN'))
        _candidate(session, job_id)
        session.rollback()
        folder = _folder()
        if folder is None:
            raise HTTPException(404, 'Soubor již není dostupný.')
        try:
            fd = os.open(f'{job_id}.wav', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            before = os.fstat(fd)
            if not _safe_links(folder, job_id, before):
                raise HTTPException(409, 'Soubor vyžaduje ruční kontrolu.')
        except FileNotFoundError:
            raise HTTPException(404, 'Soubor již není dostupný.') from None
        except OSError:
            raise HTTPException(409, 'Soubor nelze bezpečně otevřít.') from None
        finally:
            os.close(folder)
        try:
            metadata = inspect_wav_fd(fd)
        except (WorkerError, OSError, OverflowError, ValueError):
            raise HTTPException(409, 'Soubor není úplný WAV v podporovaném formátu.') from None
        os.lseek(fd, 0, os.SEEK_SET)
        digest = sha256(); remaining = before.st_size
        while remaining:
            block = os.read(fd, min(1024 * 1024, remaining))
            if not block:
                raise HTTPException(409, 'Soubor je neúplný.')
            digest.update(block)
            remaining -= len(block)
        after = os.fstat(fd)
        signature = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink)
        if signature(before) != signature(after) or not _safe_file(after) or metadata['bytes'] != after.st_size:
            raise HTTPException(409, 'Soubor se během kontroly změnil.')
        folder = _folder()
        if folder is None:
            raise HTTPException(409, 'Složka výsledků již není dostupná.')
        try:
            current = os.stat(f'{job_id}.wav', dir_fd=folder, follow_symlinks=False)
            if signature(current) != signature(after) or not _safe_links(folder, job_id, current):
                raise HTTPException(409, 'Soubor se během kontroly změnil.')
        finally:
            os.close(folder)
        session.execute(text('BEGIN'))
        _candidate(session, job_id)
        session.rollback()
        headers = {'Content-Length': str(after.st_size), 'Cache-Control': 'no-store',
                   'Content-Disposition': f'attachment; filename="newsrs-neovereno-{job_id}.wav"',
                   'X-Content-Type-Options': 'nosniff', 'Cross-Origin-Resource-Policy': 'same-origin',
                   'Content-Security-Policy': "default-src 'none'; sandbox", 'ETag': f'"{digest.hexdigest()}"'}
        response = FdResponse(fd, 0, after.st_size, status_code=200, headers=headers)
        fd = None
        return response
    except OSError:
        raise HTTPException(409, 'Soubor se nepodařilo bezpečně přečíst.') from None
    finally:
        if fd is not None:
            os.close(fd)
        _verify_slots.release()
