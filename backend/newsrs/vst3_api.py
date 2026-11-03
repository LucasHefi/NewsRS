"""Explicit, local discovery of VST3 classes in a disposable subprocess."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import stat
import tempfile
import sys
import threading
from uuid import uuid4
import wave

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.obs_video_apply import _local
from newsrs.playlist import _valid_source
from newsrs.tracks import _canonical, _latest_decision, _open_artifact, _track
from newsrs.models import GenerationJob, GenerationJobEvent, MusicArtifact, Vst3Derivation, utc_now
from newsrs.vst3_process import Vst3Error, scan_vst3_classes
from newsrs.vst3_render import RenderError, render_wav
from newsrs.vst3_snapshot import stage_vst3

router = APIRouter(prefix='/api/v1/vst3', tags=['vst3'])
_scan_lock = threading.Lock()
_render_lock = threading.Lock()


def _available():
    return sys.platform == 'linux' and not Path('/.flatpak-info').exists() and Path('/usr/bin/bwrap').is_file()


@router.get('/status')
def status(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return {'available': _available()}


class ScanInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    host_path: str = Field(min_length=1, max_length=4096)
    plugin_path: str = Field(min_length=1, max_length=4096)
    confirmed: bool

    @field_validator('host_path', 'plugin_path')
    @classmethod
    def path_is_valid(cls, value):
        if not Path(value).is_absolute() or any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError('Je nutné zadat úplnou cestu.')
        return value


class PreviewInput(ScanInput):
    artifact_id: str = Field(min_length=36, max_length=36)
    expected_decision_sequence: int = Field(ge=1, le=1000000)
    class_id: str = Field(pattern=r'^[0-9A-Fa-f]{32}$')
    snapshot_signature: str = Field(pattern=r'^[0-9a-f]{64}$')


class SaveInput(PreviewInput):
    request_id: str = Field(min_length=36, max_length=36)

    @field_validator('request_id')
    @classmethod
    def canonical_request(cls, value):
        if not _canonical(value):
            raise ValueError('Neplatný identifikátor pokusu.')
        return value


class TemporaryWaveResponse(FileResponse):
    """Keep the private preview alive only while its HTTP response is active."""
    def __init__(self, path, temporary, *, headers):
        self._temporary = temporary
        super().__init__(path, media_type='audio/wav', headers=headers)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._temporary.cleanup()


def _approved_source(session, artifact_id, expected_sequence):
    artifact, job = _track(session, artifact_id)
    decision = _latest_decision(session, artifact.id)
    source_current, lyric_current = _valid_source(session, job)
    if (decision is None or decision.decision != 'approved' or decision.sequence != expected_sequence
            or not source_current or not lyric_current):
        raise HTTPException(409, 'Skladba, její text nebo zdroj už nejsou aktuálně schválené.')
    return artifact, (artifact.id, artifact.sha256, artifact.size_bytes, job.id, job.lyric_revision_id,
                      decision.sequence)


def _stat_identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@router.post('/scan')
def scan(data: ScanInput, request: Request, response: Response):
    _local(request)
    response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed:
        raise HTTPException(422, 'Potvrďte načtení zvoleného efektu.')
    if not _available():
        raise HTTPException(409, 'Na tomto systému není místní VST3 sken zatím dostupný.')
    if not _scan_lock.acquire(blocking=False):
        raise HTTPException(409, 'Jiný efekt se právě načítá.')
    try:
        try:
            with stage_vst3(data.host_path, data.plugin_path) as snapshot:
                classes = scan_vst3_classes(snapshot['host'], snapshot['plugin'])
                signature = snapshot['signature']
        except Vst3Error as error:
            raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None
        return {'classes': classes, 'compatibility_verified': False, 'snapshot_signature': signature}
    finally:
        _scan_lock.release()


@router.post('/preview')
def preview(data: PreviewInput, request: Request, session: Session = Depends(session_for_request)):
    _local(request)
    if not data.confirmed:
        raise HTTPException(422, 'Potvrďte zpracování vybrané skladby.')
    if not _available():
        raise HTTPException(409, 'Na tomto systému není místní VST3 zpracování zatím dostupné.')
    if not _render_lock.acquire(blocking=False):
        raise HTTPException(409, 'Jiný VST3 náhled se právě připravuje.')
    temporary = None
    fd = None
    handed_off = False
    try:
        artifact, expected = _approved_source(session, data.artifact_id, data.expected_decision_sequence)
        if artifact.frames > 48_000 * 600 or artifact.size_bytes > 48_000 * 600 * 4 + 1024 * 1024:
            raise HTTPException(409, 'Skladba je pro tento náhled příliš dlouhá.')
        fd = _open_artifact(artifact)
        before = _stat_identity(os.fstat(fd))
        session.rollback()  # Never hold a SQLite read transaction during processing.
        temporary = tempfile.TemporaryDirectory(prefix='newsrs-vst3-preview-')
        root = Path(temporary.name)
        with stage_vst3(data.host_path, data.plugin_path) as snapshot:
            if not hmac.compare_digest(snapshot['signature'], data.snapshot_signature):
                raise HTTPException(409, 'Hostitel nebo balík efektu se změnil; načtěte seznam znovu.')
            source = root / 'source.wav'
            digest = hashlib.sha256()
            os.lseek(fd, 0, os.SEEK_SET)
            with source.open('xb') as output:
                remaining = expected[2]
                while remaining:
                    block = os.read(fd, min(1024 * 1024, remaining))
                    if not block:
                        raise HTTPException(409, 'Skladba se během kontroly změnila.')
                    digest.update(block)
                    output.write(block)
                    remaining -= len(block)
                if os.read(fd, 1):
                    raise HTTPException(409, 'Skladba se během kontroly změnila.')
            if digest.hexdigest() != expected[1] or _stat_identity(os.fstat(fd)) != before:
                raise HTTPException(409, 'Skladba se během kontroly změnila.')
            result = render_wav(source, root / 'preview.wav', host=snapshot['host'],
                                plugin=snapshot['plugin'], class_id=data.class_id)
        session.rollback()
        _, actual = _approved_source(session, data.artifact_id, data.expected_decision_sequence)
        try:
            path_info = (default_database_path().parent / 'music-artifacts' / f'{data.artifact_id}.wav').lstat()
        except OSError:
            raise HTTPException(409, 'Původní skladba již není dostupná.') from None
        if actual != expected or _stat_identity(os.fstat(fd)) != before or (
                path_info.st_dev, path_info.st_ino) != before[:2]:
            raise HTTPException(409, 'Původní skladba se během zpracování změnila.')
        session.rollback()
        response = TemporaryWaveResponse(root / 'preview.wav', temporary, headers={
            'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
            'X-NewsRS-Clipped-Samples': str(result['clipped_samples']),
            'X-NewsRS-Latency-Samples': str(result['latency_samples']),
            'X-NewsRS-Effect-Class': data.class_id.upper(),
            'X-NewsRS-Source-Artifact': data.artifact_id,
        })
        handed_off = True
        return response
    except (Vst3Error, RenderError, OSError) as error:
        message = str(error) if isinstance(error, (Vst3Error, RenderError)) else 'VST3 náhled nelze vytvořit.'
        raise HTTPException(409, message, headers={'Cache-Control': 'no-store'}) from None
    finally:
        if fd is not None: os.close(fd)
        if temporary is not None and not handed_off: temporary.cleanup()
        _render_lock.release()


def _saved_derivation(session: Session, request_id: str):
    return session.scalar(select(Vst3Derivation).where(Vst3Derivation.request_id == request_id))


def _saved_view(session: Session, row: Vst3Derivation):
    decision = _latest_decision(session, row.artifact_id)
    return {'artifact_id': row.artifact_id, 'request_id': row.request_id,
            'source_artifact_id': row.source_artifact_id, 'source_decision_sequence': row.source_decision_sequence,
            'class_id': row.class_id, 'snapshot_signature': row.snapshot_signature,
            'latency_samples': row.latency_samples, 'clipped_samples': row.clipped_samples,
            'status': decision.decision if decision else 'draft'}


def _match_saved(session: Session, row: Vst3Derivation, data: SaveInput):
    if (row.source_artifact_id != data.artifact_id or row.source_decision_sequence != data.expected_decision_sequence
            or row.class_id != data.class_id.upper() or row.snapshot_signature != data.snapshot_signature):
        raise HTTPException(409, 'Tento identifikátor už patří jinému zpracování.')
    return _saved_view(session, row)


@router.get('/render/{request_id}')
def rendered_status(request_id: str, request: Request, response: Response, session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not _canonical(request_id):
        raise HTTPException(404, 'Zpracování nebylo nalezeno.')
    row = _saved_derivation(session, request_id)
    if row is None:
        raise HTTPException(404, 'Zpracování nebylo nalezeno.')
    return _saved_view(session, row)


@router.post('/render')
def render_to_library(data: SaveInput, request: Request, response: Response, session: Session = Depends(session_for_request)):
    """Re-render, verify and publish a new draft; an existing source is never changed."""
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed:
        raise HTTPException(422, 'Potvrďte zpracování vybrané skladby.')
    existing = _saved_derivation(session, data.request_id)
    if existing is not None:
        return _match_saved(session, existing, data)
    artifact, source_job = _track(session, data.artifact_id)
    if source_job.engine == 'vst3' or session.get(Vst3Derivation, artifact.id) is not None:
        raise HTTPException(409, 'Další zpracování již upravené kopie zatím není podporováno.')
    # The normal preview performs isolated processing and validates the source
    # before and after the render. It is never sent to the browser here.
    rendered = preview(data, request, session)
    fd = directory_fd = staged_fd = source_fd = None
    staged_name = final_name = None
    published = commit_started = False
    try:
        fd = os.open(rendered.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        rendered_info = os.fstat(fd)
        if (not stat.S_ISREG(rendered_info.st_mode) or rendered_info.st_nlink != 1
                or not 0 < rendered_info.st_size <= 48000 * 600 * 4 + 1024 * 1024):
            raise HTTPException(409, 'Zpracovanou kopii nelze ověřit.')
        with os.fdopen(os.dup(fd), 'rb') as source_file, wave.open(source_file, 'rb') as reader:
            frames = reader.getnframes()
            if ((reader.getnchannels(), reader.getsampwidth(), reader.getframerate(), reader.getcomptype()) != (2, 2, 48000, 'NONE')
                    or frames != artifact.frames or not 0 < frames <= 48000 * 600):
                raise HTTPException(409, 'Formát zpracované kopie není platný.')
            remaining_frames = frames
            while remaining_frames:
                raw = reader.readframes(min(16384, remaining_frames))
                if not raw or len(raw) % 4:
                    raise HTTPException(409, 'Zpracovaná kopie je neúplná.')
                remaining_frames -= len(raw) // 4
        clipped = int(rendered.headers['X-NewsRS-Clipped-Samples'])
        latency = int(rendered.headers['X-NewsRS-Latency-Samples'])
        if not 0 <= clipped <= frames * 2 or not 0 <= latency <= 480000:
            raise HTTPException(409, 'Výsledek zpracování není platný.')
        path = default_database_path().parent / 'music-artifacts'
        directory_fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        directory_info = os.fstat(directory_fd)
        if directory_info.st_uid != os.getuid() or directory_info.st_mode & 0o077:
            raise HTTPException(409, 'Složka skladeb není bezpečně dostupná.')
        staged_name = '.vst3-' + secrets.token_hex(16) + '.tmp'
        staged_fd = os.open(staged_name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory_fd)
        digest = hashlib.sha256()
        os.lseek(fd, 0, os.SEEK_SET)
        remaining = rendered_info.st_size
        while remaining:
            block = os.read(fd, min(1024 * 1024, remaining))
            if not block:
                raise HTTPException(409, 'Zpracovaná kopie se změnila.')
            digest.update(block)
            view = memoryview(block)
            while view:
                count = os.write(staged_fd, view)
                if count <= 0: raise OSError('short write')
                view = view[count:]
            remaining -= len(block)
        if os.read(fd, 1) or _stat_identity(os.fstat(fd)) != _stat_identity(rendered_info):
            raise HTTPException(409, 'Zpracovaná kopie se změnila.')
        os.fsync(staged_fd)
        artifact, expected = _approved_source(session, data.artifact_id, data.expected_decision_sequence)
        source_fd = _open_artifact(artifact)
        before = _stat_identity(os.fstat(source_fd))
        session.rollback()
        session.execute(text('BEGIN IMMEDIATE'))
        existing = _saved_derivation(session, data.request_id)
        if existing is not None:
            value = _match_saved(session, existing, data)
            session.rollback()
            return value
        artifact, actual = _approved_source(session, data.artifact_id, data.expected_decision_sequence)
        source_job = session.get(GenerationJob, artifact.job_id)
        if actual != expected or source_job is None or source_job.engine == 'vst3' or session.get(Vst3Derivation, artifact.id):
            raise HTTPException(409, 'Původní skladba se během zpracování změnila.')
        original_path = os.stat(f'{artifact.id}.wav', dir_fd=directory_fd, follow_symlinks=False)
        if _stat_identity(os.fstat(source_fd)) != before or (original_path.st_dev, original_path.st_ino) != before[:2]:
            raise HTTPException(409, 'Původní skladba se během zpracování změnila.')
        staged_info = os.fstat(staged_fd)
        named_info = os.stat(staged_name, dir_fd=directory_fd, follow_symlinks=False)
        if (not stat.S_ISREG(staged_info.st_mode) or staged_info.st_nlink != 1 or staged_info.st_size != rendered_info.st_size
                or (staged_info.st_dev, staged_info.st_ino) != (named_info.st_dev, named_info.st_ino)):
            raise HTTPException(409, 'Zpracovanou kopii nelze bezpečně uložit.')
        identifier = str(uuid4()); final_name = identifier + '.wav'; now = utc_now()
        fingerprint = hashlib.sha256(json.dumps({'source':artifact.id,'decision':data.expected_decision_sequence,
            'class':data.class_id.upper(),'snapshot':data.snapshot_signature}, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        job = GenerationJob(id=identifier, idempotency_key='vst3_' + data.request_id, request_hash=fingerprint,
            lyric_revision_id=source_job.lyric_revision_id, engine='vst3', model='VST3/' + data.class_id.upper(),
            style='', steps=1, duration_seconds=source_job.duration_seconds, seed=0, status='succeeded', attempt=1,
            max_attempts=1, progress=1.0, result_id=identifier, created_at=now, updated_at=now)
        session.add(job); session.flush()
        session.add(MusicArtifact(id=identifier, job_id=identifier, sha256=digest.hexdigest(), size_bytes=rendered_info.st_size,
            frames=frames, sample_rate=48000, channels=2, sample_width=2, created_at=now)); session.flush()
        row = Vst3Derivation(artifact_id=identifier, request_id=data.request_id, source_artifact_id=artifact.id,
            source_decision_sequence=data.expected_decision_sequence, source_sha256=artifact.sha256,
            snapshot_signature=data.snapshot_signature, class_id=data.class_id.upper(), clipped_samples=clipped,
            latency_samples=latency, created_at=now)
        session.add(row)
        session.add(GenerationJobEvent(job_id=identifier, sequence=1, event='vst3_rendered', attempt=1, created_at=now))
        session.flush()
        os.link(staged_name, final_name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd, follow_symlinks=False)
        published = True
        latest_path = os.stat(f'{artifact.id}.wav', dir_fd=directory_fd, follow_symlinks=False)
        if _stat_identity(os.fstat(source_fd)) != before or (latest_path.st_dev, latest_path.st_ino) != before[:2]:
            raise HTTPException(409, 'Původní skladba se během zpracování změnila.')
        os.fsync(directory_fd)
        result = _saved_view(session, row)
        commit_started = True
        session.commit()
        return result
    except HTTPException:
        session.rollback()
        raise
    except (OSError, ValueError, KeyError, wave.Error, EOFError, IntegrityError):
        session.rollback()
        detail = ('Výsledek mohl být uložen; ověřte stav tohoto pokusu před opakováním.' if commit_started
                  else 'Zpracovanou kopii nelze bezpečně uložit.')
        raise HTTPException(409, detail, headers={'Cache-Control':'no-store'}) from None
    finally:
        if source_fd is not None: os.close(source_fd)
        if staged_fd is not None: os.close(staged_fd)
        if fd is not None: os.close(fd)
        if directory_fd is not None:
            if published and not commit_started and final_name is not None:
                try: os.unlink(final_name, dir_fd=directory_fd)
                except FileNotFoundError: pass
            if staged_name is not None:
                try: os.unlink(staged_name, dir_fd=directory_fd)
                except FileNotFoundError: pass
            os.close(directory_fd)
        rendered._temporary.cleanup()
