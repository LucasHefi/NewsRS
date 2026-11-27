"""Explicit, local discovery of VST3 classes in a disposable subprocess."""
import hashlib
import hmac
import os
from pathlib import Path
import stat
import tempfile
import sys
from uuid import uuid4
import wave

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.obs_video_apply import _local
from newsrs.music_encoding import audio_name, decode_flac
from newsrs.tracks import _canonical, _latest_decision, _open_artifact, _track
from newsrs.models import GenerationJob, LyricRevision, MusicArtifact, Vst3Derivation, Vst3Publication, utc_now
from newsrs.vst3_process import Vst3Error, scan_vst3_classes, scan_vst3_parameters
from newsrs.vst3_scan_lock import ScanLock
from newsrs.vst3_parameters import normalize_parameters, encode_parameters, decode_parameters
from newsrs.vst3_render import RenderError, render_wav
from newsrs.vst3_chain import MAX_EFFECTS, approved_depth
from newsrs.vst3_snapshot import stage_vst3
from newsrs.vst3_live_pcm import Vst3LivePCM
from newsrs.live_vst3_config import LiveVst3Config
from newsrs import vst3_flatpak, vst3_snapshot_cleanup
from newsrs.vst3_publication import (approved_source as _approved_source, stat_identity as _stat_identity,
    publication_lock, lock_is_busy, folder_fd, pending_row, candidate_state, publish, discard)

router = APIRouter(prefix='/api/v1/vst3', tags=['vst3'])
_scan_lock = ScanLock()
_render_lock = ScanLock('.vst3-preview.lock')


def _available():
    return sys.platform == 'linux' and (vst3_flatpak.available() if vst3_flatpak.in_flatpak() else Path('/usr/bin/bwrap').is_file())


@router.get('/status')
def status(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return {'available': _available()}


class SnapshotRemovalInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    confirmed: bool
    token: str = Field(pattern=r'^[a-f0-9]{32}$')


@router.get('/snapshots')
def snapshots(request: Request, response: Response):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    try:
        return vst3_snapshot_cleanup.list_snapshots()
    except OSError:
        raise HTTPException(409, 'Dočasné kopie nelze bezpečně zkontrolovat.') from None


@router.post('/snapshots/{name}/remove')
def remove_snapshot(name: str, data: SnapshotRemovalInput, request: Request, response: Response):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed:
        raise HTTPException(422, 'Potvrďte odstranění dočasné kopie.')
    try:
        vst3_snapshot_cleanup.remove_snapshot(name, data.token)
    except vst3_flatpak.SnapshotBusy:
        raise HTTPException(409, 'Jiné VST3 zpracování nebo úklid právě probíhá.') from None
    except (OSError, ValueError, UnicodeError, vst3_snapshot_cleanup.SnapshotUnsafe):
        raise HTTPException(409, 'Kopii nelze bezpečně odstranit; znovu zkontrolujte stav. Úklid mohl proběhnout jen částečně.') from None
    return {'removed': name}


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


class ParameterInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: int = Field(ge=0, le=0xffffffff)
    value: float = Field(ge=0, le=1)


class ParameterScanInput(ScanInput):
    class_id: str = Field(pattern=r'^[0-9A-Fa-f]{32}$')
    snapshot_signature: str = Field(pattern=r'^[0-9a-f]{64}$')


class PreviewInput(ParameterScanInput):
    artifact_id: str = Field(min_length=36, max_length=36)
    expected_decision_sequence: int = Field(ge=1, le=1000000)
    parameters: list[ParameterInput] = Field(default_factory=list, max_length=128)
    tail_seconds: int = Field(default=0, ge=0, le=10)

    @field_validator('parameters')
    @classmethod
    def valid_parameters(cls, value):
        normalize_parameters([item.model_dump() for item in value])
        return value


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


@router.post('/parameters')
def parameters(data: ParameterScanInput, request: Request, response: Response):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed: raise HTTPException(422, 'Potvrďte načtení zvoleného efektu.')
    if not _available(): raise HTTPException(409, 'Na tomto systému není místní VST3 sken zatím dostupný.')
    if not _scan_lock.acquire(blocking=False): raise HTTPException(409, 'Jiný efekt se právě načítá.')
    try:
        try:
            with stage_vst3(data.host_path, data.plugin_path) as snapshot:
                if not hmac.compare_digest(snapshot['signature'], data.snapshot_signature):
                    raise HTTPException(409, 'Hostitel nebo balík efektu se změnil; načtěte seznam znovu.')
                values = scan_vst3_parameters(snapshot['host'], snapshot['plugin'], data.class_id)
        except Vst3Error as error:
            raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None
        return {'class_id': data.class_id.upper(), 'snapshot_signature': data.snapshot_signature, 'parameters': values}
    finally:
        _scan_lock.release()


@router.post('/live-check')
def live_check(data: LiveVst3Config, request: Request, response: Response):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed: raise HTTPException(422, 'Potvrďte zkoušku zvoleného efektu.')
    if not _available(): raise HTTPException(409, 'Průběžná VST3 zkouška není na tomto systému dostupná.')
    if not _scan_lock.acquire(blocking=False): raise HTTPException(409, 'Jiný efekt se právě načítá.')
    try:
        try:
            with stage_vst3(data.host_path, data.plugin_path) as snapshot:
                if not hmac.compare_digest(snapshot['signature'], data.snapshot_signature):
                    raise HTTPException(409, 'Hostitel nebo balík efektu se změnil; načtěte seznam znovu.')
                with Vst3LivePCM(snapshot['host'], snapshot['plugin'], data.class_id,
                                 parameters=[item.model_dump() for item in data.parameters]) as effect:
                    output = effect.process(bytes(512 * 4))
                    if len(output) != 512 * 4: raise Vst3Error('Efekt vrátil neúplný zvukový blok.')
                    latency = effect.latency_frames
        except Vst3Error as error:
            raise HTTPException(409, f'Průběžná zkouška selhala: {error}', headers={'Cache-Control': 'no-store'}) from None
        return {'checked': True, 'frames': 512, 'sample_rate': 48000, 'latency_frames': latency}
    finally:
        _scan_lock.release()


@router.post('/preview')
def preview(data: PreviewInput, request: Request, session: Session = Depends(session_for_request)):
    return _preview(data, request, session)

def _preview(data: PreviewInput, request: Request, session: Session, *, expected_source_sha256: str | None = None):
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
        if expected_source_sha256 is not None and artifact.sha256 != expected_source_sha256:
            raise HTTPException(409, 'Otisk zdrojové skladby se změnil.')
        parent = session.get(GenerationJob, artifact.job_id)
        depth = approved_depth(session, parent, _latest_decision) if parent else None
        if depth is None or depth >= MAX_EFFECTS:
            raise HTTPException(409, 'Původ skladby nelze ověřit nebo je dosažen limit čtyř VST3 efektů.')
        if artifact.frames + data.tail_seconds * 48_000 > 48_000 * 600 or artifact.size_bytes > 48_000 * 600 * 4 + 1024 * 1024:
            raise HTTPException(409, 'Skladba je pro tento náhled příliš dlouhá.')
        fd = _open_artifact(artifact)
        encoding, frames = artifact.audio_format, artifact.frames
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
            stored = root / 'source.flac' if encoding == 'flac' else source
            with stored.open('xb') as output:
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
            if encoding == 'flac':
                with stored.open('rb') as compressed, source.open('xb') as output:
                    decode_flac(compressed.fileno(), output, frames)
                stored.unlink()
            parameters = normalize_parameters([item.model_dump() for item in data.parameters])
            result = render_wav(source, root / 'preview.wav', host=snapshot['host'],
                                plugin=snapshot['plugin'], class_id=data.class_id,
                                **({'parameters': parameters} if parameters else {}),
                                **({'tail_seconds': data.tail_seconds} if data.tail_seconds else {}))
        session.rollback()
        _, actual = _approved_source(session, data.artifact_id, data.expected_decision_sequence)
        try:
            path_info = (default_database_path().parent / 'music-artifacts' / audio_name(data.artifact_id, encoding)).lstat()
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
            'X-NewsRS-Tail-Seconds': str(data.tail_seconds),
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
            'class_id': row.class_id, 'snapshot_signature': row.snapshot_signature, 'parameters': decode_parameters(row.parameters_json),
            'latency_samples': row.latency_samples, 'clipped_samples': row.clipped_samples, 'tail_seconds': row.tail_seconds,
            'status': decision.decision if decision else 'draft'}


def _match_saved(session: Session, row: Vst3Derivation, data: SaveInput):
    if (row.source_artifact_id != data.artifact_id or row.source_decision_sequence != data.expected_decision_sequence
            or row.class_id != data.class_id.upper() or row.snapshot_signature != data.snapshot_signature
            or row.parameters_json != encode_parameters([item.model_dump() for item in data.parameters])
            or row.tail_seconds != data.tail_seconds):
        raise HTTPException(409, 'Tento identifikátor už patří jinému zpracování.')
    return _saved_view(session, row)


@router.get('/render/{request_id}')
def rendered_status(request_id: str, request: Request, response: Response, session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not _canonical(request_id):
        raise HTTPException(404, 'Zpracování nebylo nalezeno.')
    row = _saved_derivation(session, request_id)
    if row is not None:
        return {**_saved_view(session, row), 'state': 'saved'}
    pending = pending_row(session, request_id)
    if pending is None:
        raise HTTPException(404, 'Zpracování nebylo nalezeno.')
    return {'request_id':request_id, 'state':'pending', 'file_state':candidate_state(session, pending, busy=lock_is_busy())}


class RecoveryInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    confirmed: bool


@router.get('/recovery')
def recovery_list(request: Request, response: Response, offset: int = Query(default=0, ge=0, le=1000000),
                  session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    busy = lock_is_busy()
    records = session.execute(select(Vst3Publication, LyricRevision.title)
        .join(MusicArtifact, MusicArtifact.id == Vst3Publication.source_artifact_id)
        .join(GenerationJob, GenerationJob.id == MusicArtifact.job_id)
        .join(LyricRevision, LyricRevision.id == GenerationJob.lyric_revision_id)
        .order_by(Vst3Publication.created_at.desc(), Vst3Publication.request_id).offset(offset).limit(51)).all()
    return {'items':[{'request_id':row.request_id,'title':title,'file_state':candidate_state(session,row,busy=busy)}
                     for row,title in records[:50]], 'offset':offset,
            'next_offset':offset+50 if len(records)>50 and offset+50<=1000000 else None}


@router.post('/recovery/{request_id}/recover')
def recover_render(request_id: str, data: RecoveryInput, request: Request, response: Response,
                   session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed: raise HTTPException(422, 'Potvrďte kontrolu a obnovení kopie.')
    if not _canonical(request_id): raise HTTPException(404, 'Záznam uložení nebyl nalezen.')
    try:
        with publication_lock():
            return publish(session,request_id,recovered=True)
    except OSError:
        raise HTTPException(409, 'Uložení nelze obnovit; před opakováním zkontrolujte stav.') from None


@router.post('/recovery/{request_id}/discard')
def discard_render(request_id: str, data: RecoveryInput, request: Request, response: Response,
                   session: Session = Depends(session_for_request)):
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed: raise HTTPException(422, 'Potvrďte odstranění rozpracovaného uložení.')
    if not _canonical(request_id): raise HTTPException(404, 'Záznam uložení nebyl nalezen.')
    try:
        with publication_lock():
            return discard(session,request_id)
    except OSError:
        raise HTTPException(409, 'Rozpracované uložení nelze bezpečně odstranit.') from None


@router.post('/render')
def render_to_library(data: SaveInput, request: Request, response: Response, session: Session = Depends(session_for_request)):
    return _render_to_library(data, request, response, session)

def _render_to_library(data: SaveInput, request: Request, response: Response, session: Session, *, expected_source_sha256: str | None = None):
    """Render and durably record a recoverable, unapproved library copy."""
    _local(request); response.headers['Cache-Control'] = 'no-store'
    if not data.confirmed:
        raise HTTPException(422, 'Potvrďte zpracování vybrané skladby.')
    with publication_lock():
        existing = _saved_derivation(session, data.request_id)
        if existing is not None:
            if expected_source_sha256 is not None and existing.source_sha256 != expected_source_sha256:
                raise HTTPException(409, 'Otisk zdrojové skladby neodpovídá uloženému výsledku.')
            return _match_saved(session, existing, data)
        if pending_row(session, data.request_id) is not None:
            raise HTTPException(409, 'Tento pokus čeká na kontrolu v přerušených VST3 uloženích.')
        artifact, _ = _track(session, data.artifact_id)
        rendered = _preview(data, request, session, expected_source_sha256=expected_source_sha256)
        fd = directory_fd = staged_fd = None
        try:
            fd = os.open(rendered.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            rendered_info = os.fstat(fd)
            if (not stat.S_ISREG(rendered_info.st_mode) or rendered_info.st_nlink != 1
                    or not 0 < rendered_info.st_size <= 48000 * 600 * 4 + 1024 * 1024):
                raise HTTPException(409, 'Zpracovanou kopii nelze ověřit.')
            with os.fdopen(os.dup(fd), 'rb') as source_file, wave.open(source_file, 'rb') as reader:
                frames = reader.getnframes()
                if ((reader.getnchannels(), reader.getsampwidth(), reader.getframerate(), reader.getcomptype()) != (2, 2, 48000, 'NONE')
                        or frames != artifact.frames + data.tail_seconds * 48000 or not 0 < frames <= 48000 * 600):
                    raise HTTPException(409, 'Formát zpracované kopie není platný.')
                remaining_frames = frames
                while remaining_frames:
                    raw = reader.readframes(min(16384, remaining_frames))
                    if not raw or len(raw) % 4: raise HTTPException(409, 'Zpracovaná kopie je neúplná.')
                    remaining_frames -= len(raw) // 4
            clipped = int(rendered.headers['X-NewsRS-Clipped-Samples'])
            latency = int(rendered.headers['X-NewsRS-Latency-Samples'])
            if not 0 <= clipped <= frames * 2 or not 0 <= latency <= 480000:
                raise HTTPException(409, 'Výsledek zpracování není platný.')
            digest = hashlib.sha256(); os.lseek(fd, 0, os.SEEK_SET); remaining = rendered_info.st_size
            while remaining:
                block = os.read(fd, min(1024 * 1024, remaining))
                if not block: raise HTTPException(409, 'Zpracovaná kopie je neúplná.')
                digest.update(block); remaining -= len(block)
            if os.read(fd, 1) or _stat_identity(os.fstat(fd)) != _stat_identity(rendered_info):
                raise HTTPException(409, 'Zpracovaná kopie se změnila.')
            artifact, expected = _approved_source(session, data.artifact_id, data.expected_decision_sequence)
            session.rollback(); session.execute(text('BEGIN IMMEDIATE'))
            existing = _saved_derivation(session, data.request_id)
            if existing is not None:
                if expected_source_sha256 is not None and existing.source_sha256 != expected_source_sha256:
                    raise HTTPException(409, 'Otisk zdrojové skladby neodpovídá uloženému výsledku.')
                value = _match_saved(session, existing, data); session.rollback(); return value
            if pending_row(session, data.request_id) is not None:
                raise HTTPException(409, 'Tento pokus čeká na kontrolu v přerušených VST3 uloženích.')
            artifact, actual = _approved_source(session, data.artifact_id, data.expected_decision_sequence)
            if expected_source_sha256 is not None and artifact.sha256 != expected_source_sha256:
                raise HTTPException(409, 'Otisk zdrojové skladby se změnil.')
            parent = session.get(GenerationJob, artifact.job_id)
            depth = approved_depth(session, parent, _latest_decision) if parent else None
            if actual != expected or depth is None or depth >= MAX_EFFECTS:
                raise HTTPException(409, 'Původní skladba se během zpracování změnila.')
            count = session.scalar(select(func.count()).select_from(Vst3Publication))
            if count >= 1000:
                raise HTTPException(409, 'Je evidováno příliš mnoho přerušených VST3 uložení; nejprve je zkontrolujte.')
            row = Vst3Publication(request_id=data.request_id, artifact_id=str(uuid4()), source_artifact_id=artifact.id,
                source_decision_sequence=data.expected_decision_sequence, source_sha256=artifact.sha256,
                snapshot_signature=data.snapshot_signature, class_id=data.class_id.upper(),
                parameters_json=encode_parameters([item.model_dump() for item in data.parameters]), tail_seconds=data.tail_seconds, clipped_samples=clipped,
                latency_samples=latency, output_sha256=digest.hexdigest(), size_bytes=rendered_info.st_size,
                frames=frames, created_at=utc_now())
            session.add(row); session.commit()
            # The recovery record is durable before a library staging file is
            # created. A crash at any following point can be inspected later.
            directory_fd = folder_fd()
            name = '.vst3-' + data.request_id + '.tmp'
            staged_fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory_fd)
            os.lseek(fd, 0, os.SEEK_SET); remaining = rendered_info.st_size; copied = hashlib.sha256()
            while remaining:
                block = os.read(fd, min(1024 * 1024, remaining))
                if not block: raise HTTPException(409, 'Zpracovaná kopie je neúplná.')
                copied.update(block); view = memoryview(block)
                while view:
                    count = os.write(staged_fd, view)
                    if count <= 0: raise OSError('short write')
                    view = view[count:]
                remaining -= len(block)
            if os.read(fd, 1) or copied.hexdigest() != digest.hexdigest() or _stat_identity(os.fstat(fd)) != _stat_identity(rendered_info):
                raise HTTPException(409, 'Zpracovaná kopie se změnila.')
            os.fsync(staged_fd); os.fsync(directory_fd)
            publish(session, data.request_id, recovered=False)
            row = _saved_derivation(session, data.request_id)
            if row is None: raise HTTPException(409, 'Uložení nelze potvrdit; ověřte stav pokusu.')
            return _saved_view(session, row)
        except HTTPException:
            session.rollback(); raise
        except (OSError, ValueError, KeyError, wave.Error, EOFError, IntegrityError):
            session.rollback()
            raise HTTPException(409, 'Uložení nelze potvrdit; ověřte stav pokusu a přerušená VST3 uložení.', headers={'Cache-Control':'no-store'}) from None
        finally:
            if staged_fd is not None: os.close(staged_fd)
            if directory_fd is not None: os.close(directory_fd)
            if fd is not None: os.close(fd)
            rendered._temporary.cleanup()
