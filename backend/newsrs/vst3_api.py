"""Explicit, local discovery of VST3 classes in a disposable subprocess."""
import hashlib
import hmac
import os
from pathlib import Path
import tempfile
import sys
import threading

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.obs_video_apply import _local
from newsrs.playlist import _valid_source
from newsrs.tracks import _latest_decision, _open_artifact, _track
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
