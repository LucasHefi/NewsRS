"""Verified WAV artifacts and explicit, versioned editorial decisions."""
from hashlib import sha256
from collections import OrderedDict
from datetime import datetime, time, timedelta, timezone
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from uuid import UUID
from typing import Annotated, Literal
from threading import BoundedSemaphore, Lock

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.music_encoding import MEDIA_TYPE, audio_name, decode_flac
from newsrs.music_duration import FULL_TEXT_DURATION
from newsrs.track_audio_deletion import prepare_audio_deletion
from newsrs.vst3_parameters import decode_parameters
from newsrs.feeds import session_for_request
from newsrs.lyrics import _current, _document_sources_confirmed, _view as lyric_view
from newsrs.models import ArticleRevision, CreationSetRevision, GenerationJob, GenerationJobEvent, LyricDocument, LyricRevision, MusicArtifact, MusicStyleRevision, PlaylistEntry, PlaylistPlaybackEvent, PlaylistRules, TrackAgentDecision, TrackDecision, Vst3Derivation, utc_now

router = APIRouter(prefix="/api/v1/tracks", tags=["tracks"])
_verified_files: OrderedDict[tuple, None] = OrderedDict()
_verified_lock = Lock()
_download_slots = BoundedSemaphore(2)
_decode_slots = BoundedSemaphore(2)
_MAX_DOWNLOAD = 512 * 1024 * 1024


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected", "draft"]
    expected_sequence: int = Field(ge=0, le=1000000)


class TrackDelete(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_sequence: int = Field(ge=0, le=1000000)
    permanent: bool = False


def _track(session: Session, artifact_id: str, *, include_deleted: bool = False):
    if not _canonical(artifact_id):
        raise HTTPException(status_code=404, detail="Skladba nebyla nalezena.")
    artifact = session.get(MusicArtifact, artifact_id)
    if artifact is None or (artifact.deleted_at is not None and not include_deleted):
        raise HTTPException(status_code=404, detail="Skladba nebyla nalezena.")
    job = session.get(GenerationJob, artifact.job_id)
    if job is None or job.status != "succeeded" or job.result_id != artifact.id:
        raise HTTPException(status_code=404, detail="Skladba nebyla nalezena.")
    return artifact, job


def _latest_decision(session: Session, artifact_id: str):
    return session.scalar(select(TrackDecision).where(TrackDecision.artifact_id == artifact_id)
                          .order_by(TrackDecision.sequence.desc()).limit(1))


def _canonical(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _artifact_present(artifact: MusicArtifact) -> bool:
    """Cheap availability check; the audio endpoint still verifies the bytes."""
    if not _canonical(artifact.id):
        return False
    directory = default_database_path().parent / 'music-artifacts'
    fd = None
    try:
        if sys.platform == 'win32':
            from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
            directory = directory.absolute()
            if not directory.anchor:
                return False
            with hold_directory_tree(Path(directory.anchor), directory):
                require_private_directory_acl(directory)
                fd = open_existing_regular_file(directory / audio_name(artifact.id, artifact.audio_format))
        else:
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info = os.fstat(directory_fd)
                if info.st_uid != os.getuid() or info.st_mode & 0o077:
                    return False
                fd = os.open(audio_name(artifact.id, artifact.audio_format), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            finally:
                os.close(directory_fd)
        info = os.fstat(fd)
        return stat.S_ISREG(info.st_mode) and info.st_size == artifact.size_bytes
    except OSError:
        return False
    finally:
        if fd is not None:
            os.close(fd)


def _open_artifact(artifact: MusicArtifact, *, with_signature: bool = False):
    directory = default_database_path().parent / "music-artifacts"
    try:
        if sys.platform == 'win32':
            from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
            directory = directory.absolute()
            if not _canonical(artifact.id) or not directory.anchor:
                raise OSError('Invalid artifact path')
            with hold_directory_tree(Path(directory.anchor), directory):
                require_private_directory_acl(directory)
                fd = open_existing_regular_file(directory / audio_name(artifact.id, artifact.audio_format))
        else:
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                directory_info = os.fstat(directory_fd)
                if directory_info.st_uid != os.getuid() or directory_info.st_mode & 0o077:
                    raise HTTPException(status_code=409, detail="Složka skladeb není bezpečně dostupná.")
                # Inspect unusual files without waiting for a writer on a FIFO.
                fd = os.open(audio_name(artifact.id, artifact.audio_format), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            finally:
                os.close(directory_fd)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Zvukový soubor není dostupný.") from None
    except OSError:
        raise HTTPException(status_code=409, detail="Zvukový soubor nelze bezpečně otevřít.") from None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size != artifact.size_bytes:
            raise HTTPException(status_code=409, detail="Zvukový soubor neodpovídá uloženému záznamu.")
        signature = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns, artifact.sha256)
        with _verified_lock:
            cached = sys.platform != 'win32' and signature in _verified_files
            if cached: _verified_files.move_to_end(signature)
        if not cached:
            digest = sha256()
            remaining = before.st_size
            while remaining:
                chunk = os.read(fd, min(1024 * 1024, remaining))
                if not chunk:
                    raise HTTPException(status_code=409, detail="Zvukový soubor se změnil nebo je poškozený.")
                digest.update(chunk)
                remaining -= len(chunk)
            if os.read(fd, 1):
                raise HTTPException(status_code=409, detail="Zvukový soubor se změnil nebo je poškozený.")
            after = os.fstat(fd)
            if (digest.hexdigest() != artifact.sha256 or signature[:5] !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
                raise HTTPException(status_code=409, detail="Zvukový soubor se změnil nebo je poškozený.")
            if sys.platform != 'win32':
                with _verified_lock:
                    _verified_files[signature] = None; _verified_files.move_to_end(signature)
                    while len(_verified_files) > 128: _verified_files.popitem(last=False)
        return (fd, signature[:5]) if with_signature else fd
    except Exception:
        os.close(fd)
        raise


def _range(value: str | None, size: int) -> tuple[int, int, int]:
    if value is None:
        return 0, size - 1, 200
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value.strip())
    if not match or not any(match.groups()):
        raise ValueError
    first, last = match.groups()
    if not first:
        suffix = int(last)
        if suffix <= 0:
            raise ValueError
        return max(0, size - suffix), size - 1, 206
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start >= size or end < start:
        raise ValueError
    return start, end, 206


class FdResponse(StreamingResponse):
    def __init__(self, fd: int, start: int, length: int, *, status_code: int, headers: dict[str, str], media_type: str = "audio/wav"):
        self._fd = fd
        os.lseek(fd, start, os.SEEK_SET)
        def chunks():
            remaining = length
            while remaining:
                block = os.read(fd, min(65536, remaining))
                if not block:
                    break
                remaining -= len(block)
                yield block
        super().__init__(chunks(), status_code=status_code, headers=headers, media_type=media_type)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            os.close(self._fd)


class DownloadResponse(FdResponse):
    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            _download_slots.release()


def _snapshot_artifact(artifact: MusicArtifact) -> int:
    """Copy and hash the bytes that will be sent, independently of the source."""
    if not 0 < artifact.size_bytes <= _MAX_DOWNLOAD:
        raise HTTPException(409, 'Velikost skladby není podporována.')
    source = _open_artifact(artifact)
    try:
        digest = sha256()
        remaining = artifact.size_bytes
        os.lseek(source, 0, os.SEEK_SET)
        with tempfile.TemporaryFile(mode='w+b') as copy:
            while remaining:
                block = os.read(source, min(1024 * 1024, remaining))
                if not block:
                    raise HTTPException(409, 'Soubor se během přípravy změnil.')
                copy.write(block); digest.update(block); remaining -= len(block)
            if os.read(source, 1) or digest.hexdigest() != artifact.sha256:
                raise HTTPException(409, 'Soubor se během přípravy změnil.')
            copy.flush()
            return os.dup(copy.fileno())
    except OSError:
        raise HTTPException(409, 'Kopii skladby nelze připravit. Zkontrolujte dostupné místo.') from None
    finally:
        os.close(source)


@router.get('/{artifact_id}/download')
def download_track(artifact_id: str, session: Session = Depends(session_for_request)):
    if not _download_slots.acquire(blocking=False):
        raise HTTPException(429, 'Již probíhá příprava nebo stahování dvou skladeb.')
    output_fd = None
    transferred = False
    try:
        artifact, _ = _track(session, artifact_id)
        output_fd = _snapshot_artifact(artifact)
        headers = {'Content-Length': str(artifact.size_bytes), 'Cache-Control': 'private, no-store',
                   'Content-Disposition': f'attachment; filename="newsrs-{audio_name(artifact_id, artifact.audio_format)}"',
                   'X-Content-Type-Options': 'nosniff', 'ETag': f'"{artifact.sha256}"'}
        response = DownloadResponse(output_fd, 0, artifact.size_bytes, status_code=200, headers=headers,
                                    media_type=MEDIA_TYPE[artifact.audio_format])
        transferred = True
        return response
    finally:
        if not transferred:
            if output_fd is not None: os.close(output_fd)
            _download_slots.release()


@router.get("")
def list_tracks(response: Response, limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000),
                q: str | None = Query(default=None, max_length=200),
                status: Literal['draft', 'approved', 'rejected'] | None = None,
                playlist_eligible: bool = False,
                artifact_id: str | None = Query(default=None, max_length=36),
                lyric_document_id: str | None = Query(default=None, max_length=36),
                deleted: bool = False,
                session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text("BEGIN"))
    query = (select(MusicArtifact, GenerationJob, LyricRevision, LyricDocument, ArticleRevision)
        .join(GenerationJob, GenerationJob.id == MusicArtifact.job_id)
        .join(LyricRevision, LyricRevision.id == GenerationJob.lyric_revision_id)
        .join(LyricDocument, LyricDocument.id == LyricRevision.document_id)
        .join(ArticleRevision, ArticleRevision.id == LyricDocument.article_revision_id)
        .where(GenerationJob.status == "succeeded", GenerationJob.result_id == MusicArtifact.id))
    if deleted:
        if playlist_eligible:
            raise HTTPException(422, 'Smazané skladby nejsou dostupné pro playlist.')
        query = query.where(MusicArtifact.deleted_at.is_not(None), MusicArtifact.audio_purge.is_distinct_from('done'))
    else:
        query = query.where(MusicArtifact.deleted_at.is_(None))
    if q and (search := q.strip().casefold()):
        query = query.where(or_(func.newsrs_casefold(LyricRevision.title).contains(search, autoescape=True),
                                func.newsrs_casefold(LyricDocument.source_title).contains(search, autoescape=True),
                                func.newsrs_casefold(ArticleRevision.title).contains(search, autoescape=True),
                                func.newsrs_casefold(GenerationJob.model).contains(search, autoescape=True)))
    if playlist_eligible and status not in (None, 'approved'):
        raise HTTPException(422, 'Pro playlist lze vybírat jen schválené skladby.')
    if status is not None or playlist_eligible:
        latest = (select(TrackDecision.decision).where(TrackDecision.artifact_id == MusicArtifact.id)
                  .order_by(TrackDecision.sequence.desc()).limit(1).scalar_subquery())
        query = query.where(func.coalesce(latest, 'draft') == (status or 'approved'))
    if playlist_eligible:
        query = query.where(~select(PlaylistEntry.id).where(PlaylistEntry.artifact_id == MusicArtifact.id).exists())
    if artifact_id is not None:
        if not _canonical(artifact_id):
            raise HTTPException(422, 'Identifikátor skladby není platný.')
        query = query.where(MusicArtifact.id == artifact_id)
    if lyric_document_id is not None:
        if not _canonical(lyric_document_id):
            raise HTTPException(422, 'Identifikátor textu není platný.')
        # Keep historical revisions and VST3 descendants discoverable; their
        # current approval and source validity are reported separately below.
        query = query.where(LyricDocument.id == lyric_document_id)
    query = query.order_by((MusicArtifact.deleted_at if deleted else MusicArtifact.created_at).desc(), MusicArtifact.id)
    # Eligibility also depends on the filesystem and on the complete source
    # and effect lineage. Apply pagination only after those checks.
    if not playlist_eligible:
        query = query.offset(offset).limit(limit)
    rows = session.execute(query.execution_options(yield_per=128) if playlist_eligible else query)
    result = []
    eligible_seen = 0
    from newsrs.playlist import _valid_source
    from newsrs.vst3_chain import trace
    for artifact, job, lyric, document, article in rows:
        present = _artifact_present(artifact)
        if playlist_eligible and not present:
            continue
        source_current, lyric_current = _valid_source(session, job)
        if playlist_eligible:
            if not (present and source_current and lyric_current):
                continue
            eligible_seen += 1
            if eligible_seen <= offset:
                continue
        decision = _latest_decision(session, artifact.id)
        derivation = session.get(Vst3Derivation, artifact.id) if job.engine == 'vst3' else None
        chain = trace(session, job) if job.engine == 'vst3' else []
        result.append({"id": artifact.id, "title": lyric.title, "model": job.model,
                       "status": decision.decision if decision else "draft", "decision_sequence": decision.sequence if decision else 0,
                       "decision_origin": 'agent' if decision and session.get(TrackAgentDecision, decision.id) else 'unknown',
                       "duration_seconds": artifact.frames / artifact.sample_rate,
                       "audio_format": artifact.audio_format,
                       "requested_duration_seconds": job.duration_seconds if job.engine != 'vst3' and job.duration_seconds != FULL_TEXT_DURATION else None,
                       "created_at": artifact.created_at,
                       "source_title": document.source_title, "article_title": article.title, "file_present": present,
                       "source_current": source_current, "lyric_current": lyric_current,
                       "purge_pending": artifact.audio_purge == 'pending',
                       "vst3_chain": ([{"artifact_id": item.artifact_id, "source_artifact_id": item.source_artifact_id,
                           "source_decision_sequence": item.source_decision_sequence, "class_id": item.class_id,
                           "snapshot_signature": item.snapshot_signature, "parameters": decode_parameters(item.parameters_json),
                           "tail_seconds": item.tail_seconds, "latency_samples": item.latency_samples,
                           "clipped_samples": item.clipped_samples} for item in chain] if chain is not None else None),
                       "vst3_derivation": ({"source_artifact_id": derivation.source_artifact_id,
                          "source_decision_sequence": derivation.source_decision_sequence,
                          "class_id": derivation.class_id, "snapshot_signature": derivation.snapshot_signature,
                          "parameters": decode_parameters(derivation.parameters_json),
                          "tail_seconds": derivation.tail_seconds,
                          "latency_samples": derivation.latency_samples, "clipped_samples": derivation.clipped_samples,
                          "recovered": bool(session.scalar(select(GenerationJobEvent.id).where(
                              GenerationJobEvent.job_id == job.id, GenerationJobEvent.event == 'vst3_recovered').limit(1)))}
                          if derivation else None)})
        if playlist_eligible and len(result) >= limit:
            break
    return result


@router.get('/{artifact_id}/detail')
def track_detail(artifact_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN'))
    artifact, job = _track(session, artifact_id)
    revision = session.get(LyricRevision, job.lyric_revision_id)
    document = session.get(LyricDocument, revision.document_id)
    lyric = lyric_view(session, document)
    style = session.get(MusicStyleRevision, job.style_revision_id) if job.style_revision_id else None
    preset = session.get(CreationSetRevision, job.creation_set_revision_id) if job.creation_set_revision_id else None
    events = session.scalars(select(GenerationJobEvent).where(GenerationJobEvent.job_id == job.id)
                             .order_by(GenerationJobEvent.sequence)).all()
    started = next((event.created_at for event in reversed(events)
                    if event.event == 'started' and event.attempt == job.attempt), None)
    finished = next((event.created_at for event in reversed(events)
                     if event.event == 'succeeded' and event.attempt == job.attempt), None)
    queued = next((event.created_at for event in events if event.event == 'queued'), None)
    first_started = next((event.created_at for event in events if event.event == 'started'), None)
    utc_today = datetime.now(timezone.utc).date()
    first_day = utc_today - timedelta(days=6)
    playback = select(PlaylistPlaybackEvent).where(PlaylistPlaybackEvent.artifact_id == artifact.id)
    total, last = session.execute(playback.with_only_columns(func.count(), func.max(PlaylistPlaybackEvent.created_at))).one()
    day = func.date(PlaylistPlaybackEvent.created_at)
    counts = dict(session.execute(playback.with_only_columns(day, func.count()).where(
        PlaylistPlaybackEvent.created_at >= datetime.combine(first_day, time.min, timezone.utc)).group_by(day)).all())
    days = [(first_day + timedelta(days=index)).isoformat() for index in range(7)]
    return {
        'id': artifact.id,
        'lyric': {'id': document.id, 'revision_id': revision.id, 'title': revision.title,
                  'body': revision.body, 'sequence': revision.sequence, 'current': revision.id == lyric.current.id,
                  'available': document.deleted_at is None,
                  'generation': lyric.generation, 'sources': lyric.sources},
        'generation': {
            'engine': job.engine, 'model': job.model, 'instruction': job.style,
            'style': {'id': style.style_id, 'name': style.name, 'sequence': style.sequence} if style else None,
            'preset': {'id': preset.set_id, 'name': preset.name, 'sequence': preset.sequence} if preset else None,
            'full_text': job.engine != 'vst3' and job.duration_seconds == FULL_TEXT_DURATION,
            'steps': job.steps, 'seed': job.seed,
            'wait_seconds': (first_started - queued).total_seconds() if queued and first_started and first_started >= queued else None,
            'render_seconds': (finished - started).total_seconds() if started and finished and finished >= started else None,
            'events': [{'kind': event.event, 'at': event.created_at, 'attempt': event.attempt} for event in events],
        },
        'playback': {'total': total, 'last': last,
                     'days': [{'date': date, 'count': counts.get(date, 0)} for date in days]},
    }


def _archive_track(session, artifact, job):
    from newsrs import playlist, song_wizard

    if artifact.deleted_at is not None:
        return
    entry = session.scalar(select(PlaylistEntry).where(PlaylistEntry.artifact_id == artifact.id))
    if entry:
        playing = session.execute(text('''SELECT 1 FROM playlist_playback_lease
            WHERE reported_entry_id = :entry AND expires_unix > :now'''),
            {'entry': entry.id, 'now': utc_now().timestamp()}).first()
        if playing:
            raise HTTPException(409, 'Skladba se právě přehrává. Před smazáním přehrávání zastavte.')
    song_wizard.abandon_deleted_input(session, artifact_id=artifact.id, job_id=job.id)
    if entry:
        session.delete(entry)
        playlist._record(session, playlist._state(session), 'removed', artifact.id)
    artifact.deleted_at = utc_now()


@router.delete('/{artifact_id}', status_code=204)
def delete_track(artifact_id: str, data: TrackDelete, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    artifact, job = _track(session, artifact_id, include_deleted=True)
    decision = _latest_decision(session, artifact_id)
    if data.expected_sequence != (decision.sequence if decision else 0):
        raise HTTPException(409, 'Stav skladby se mezitím změnil. Obnovte seznam.')
    if not data.permanent or artifact.audio_purge == 'done':
        _archive_track(session, artifact, job)
        session.commit()
        return Response(status_code=204)

    pending = artifact.audio_purge == 'pending'
    try:
        with prepare_audio_deletion(default_database_path().parent, artifact_id, artifact.audio_format) as remove_audio:
            _archive_track(session, artifact, job)
            artifact.audio_purge = 'pending'
            session.commit()
            pending = True

            # A committed intent keeps a failed write or a crash retryable.
            session.execute(text('BEGIN IMMEDIATE'))
            artifact, _ = _track(session, artifact_id, include_deleted=True)
            if artifact.audio_purge != 'done':
                remove_audio()
                artifact.audio_purge = 'done'
            session.commit()
    except OSError:
        message = ('Trvalé smazání zvuku čeká na dokončení. Zkuste ho znovu v části Smazané.' if pending else
                   'Zvukový soubor nelze bezpečně smazat. Ověřte přístup k souboru a případné další odkazy na něj.')
        raise HTTPException(409, message) from None
    return Response(status_code=204)


@router.get("/{artifact_id}/decisions")
def decision_history(artifact_id: str, limit: int = Query(default=100, ge=1, le=200),
                     offset: int = Query(default=0, ge=0, le=1000000),
                     session: Session = Depends(session_for_request)):
    _track(session, artifact_id)
    decisions = session.scalars(select(TrackDecision).where(TrackDecision.artifact_id == artifact_id)
                                .order_by(TrackDecision.sequence.desc()).offset(offset).limit(limit))
    return [{"sequence": d.sequence, "decision": d.decision, "created_at": d.created_at,
             "origin": 'agent' if session.get(TrackAgentDecision, d.id) else 'unknown'} for d in decisions]


@router.post("/{artifact_id}/decisions", status_code=201)
def decide_track(artifact_id: str, data: DecisionInput, session: Session = Depends(session_for_request),
                 request_id: Annotated[str | None, Header(alias="X-NewsRS-Request-ID", max_length=36)] = None):
    if request_id is not None and not _canonical(request_id):
        raise HTTPException(status_code=422, detail="Neplatný identifikátor rozhodnutí o skladbě.")
    return _decide_track(artifact_id, data, session, request_id=request_id)


@router.get("/{artifact_id}/decision-receipts/{request_id}")
def decision_receipt(artifact_id: str, request_id: str, response: Response,
                     session: Session = Depends(session_for_request)):
    _track(session, artifact_id)
    decision = session.get(TrackDecision, request_id) if _canonical(request_id) else None
    if decision is None or decision.artifact_id != artifact_id or session.get(TrackAgentDecision, request_id):
        raise HTTPException(status_code=404, detail="Potvrzení tohoto rozhodnutí zatím není k dispozici.")
    response.headers["Cache-Control"] = "private, no-store"
    return _decision_receipt(decision)


def _decision_receipt(decision: TrackDecision):
    return {"request_id": decision.id, "artifact_id": decision.artifact_id, "sequence": decision.sequence,
            "decision": decision.decision, "created_at": decision.created_at}


def _decide_track(artifact_id: str, data: DecisionInput, session: Session, *, agent: bool = False, expected_sha256: str | None = None, review_id: str | None = None, submit_request: bool = False, request_id: str | None = None):
    # Verify bytes before acquiring the database write lock. Keep the descriptor
    # open to detect ordinary in-place writes until the decision is committed.
    artifact, _ = _track(session, artifact_id)
    if expected_sha256 is not None and artifact.sha256 != expected_sha256:
        raise HTTPException(status_code=409, detail='Skladba se změnila; znovu ji zkontrolujte.')
    expected_file = (artifact.id, artifact.sha256, artifact.size_bytes)
    fd = _open_artifact(artifact) if data.decision == "approved" else None
    try:
        before = os.fstat(fd) if fd is not None else None
        session.rollback()
        session.execute(text("BEGIN IMMEDIATE"))
        artifact, job = _track(session, artifact_id)
        if (artifact.id, artifact.sha256, artifact.size_bytes) != expected_file:
            raise HTTPException(status_code=409, detail="Záznam skladby se během kontroly změnil.")
        if request_id is not None and session.get(TrackDecision, request_id) is not None:
            raise HTTPException(status_code=409, detail="Tento identifikátor rozhodnutí už byl použit.")
        if agent:
            from newsrs.agent_review import require_track_execution
            prior_result = require_track_execution(session, artifact_id, data.decision, data.expected_sequence, expected_sha256, review_id, submit_request)
            if prior_result is not None:
                session.commit(); return prior_result
        previous = _latest_decision(session, artifact.id)
        sequence = previous.sequence if previous else 0
        if data.expected_sequence != sequence:
            raise HTTPException(status_code=409, detail="Stav skladby se mezitím změnil; obnovte seznam.")
        if data.decision == "approved":
            lyric = session.get(LyricRevision, job.lyric_revision_id)
            document = session.get(LyricDocument, lyric.document_id)
            article = session.get(ArticleRevision, document.article_revision_id)
            from newsrs.playlist import _valid_source
            source_current, lyric_current = _valid_source(session, job)
            if not source_current or not lyric_current:
                raise HTTPException(status_code=409, detail="Zdroj nebo text už nejsou aktuálně schválené.")
            after = os.fstat(fd)
            try:
                path_info = (default_database_path().parent / "music-artifacts" / audio_name(artifact.id, artifact.audio_format)).lstat()
            except OSError:
                raise HTTPException(status_code=409, detail="Zvukový soubor již není dostupný.") from None
            if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                or (after.st_dev, after.st_ino) != (path_info.st_dev, path_info.st_ino)):
                raise HTTPException(status_code=409, detail="Zvukový soubor se během kontroly změnil.")
        decision = TrackDecision(id=request_id, artifact_id=artifact.id, sequence=sequence + 1, decision=data.decision)
        session.add(decision)
        if agent:
            session.flush()
            session.add(TrackAgentDecision(decision_id=decision.id))
        playlist_result = 'not_applicable'
        if data.decision == 'approved':
            # Avoid a top-level cycle: the playlist also uses track verification.
            from newsrs import playlist
            rules = session.get(PlaylistRules, 'main')
            if not rules or not rules.auto_add_approved:
                playlist_result = 'disabled'
            elif previous and previous.decision == 'approved':
                playlist_result = 'already_approved'
            else:
                state = playlist._state(session)
                entries = playlist._entries(session)
                if any(entry.artifact_id == artifact.id for entry in entries):
                    playlist_result = 'already_present'
                elif len(entries) >= playlist.MAX_ENTRIES:
                    playlist_result = 'full'
                else:
                    session.add(PlaylistEntry(artifact_id=artifact.id, position=entries[-1].position + 1 if entries else 0))
                    playlist._record(session, state, 'added', artifact.id, origin='approval')
                    playlist_result = 'added'
        if review_id is not None:
            from newsrs.agent_review import accept_in_transaction
            accept_in_transaction(session, review_id, decision.sequence, playlist_result)
        session.commit()
        if request_id is not None:
            return {**_decision_receipt(decision), "playlist_result": playlist_result}
        return {"sequence": decision.sequence, "decision": decision.decision, "created_at": decision.created_at,
                "playlist_result": playlist_result}
    finally:
        if fd is not None:
            os.close(fd)


def _wave_stream(fd: int, frames: int):
    """Prepare a bounded WAV view for existing PCM consumers."""
    if not _decode_slots.acquire(blocking=False):
        raise HTTPException(429, 'Právě se připravují jiné zvukové soubory.')
    try:
        before = os.fstat(fd)
        with tempfile.TemporaryFile(mode='w+b') as output:
            decode_flac(fd, output, frames)
            after = os.fstat(fd)
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise OSError('Zvukový soubor se během čtení změnil.')
            output.seek(0)
            digest = sha256()
            while block := output.read(1024 * 1024):
                digest.update(block)
            return os.dup(output.fileno()), output.tell(), digest.hexdigest()
    except OSError:
        raise HTTPException(409, 'Skladbu FLAC nelze bezpečně připravit k přehrávání.') from None
    finally:
        _decode_slots.release()


@router.api_route("/{artifact_id}/audio", methods=["GET", "HEAD"])
def stream_track(artifact_id: str, request: Request, session: Session = Depends(session_for_request), native: bool = False):
    artifact, _ = _track(session, artifact_id)
    fd = _open_artifact(artifact)
    size, digest, media_type = artifact.size_bytes, artifact.sha256, MEDIA_TYPE[artifact.audio_format]
    if artifact.audio_format == 'flac' and not native:
        try:
            wave_fd, size, digest = _wave_stream(fd, artifact.frames)
        finally:
            os.close(fd)
        fd = wave_fd
        media_type = 'audio/wav'
    etag = f'"{digest}"'
    value = request.headers.get("range")
    if request.headers.get("if-range") not in (None, etag):
        value = None
    try:
        start, end, code = _range(value, size)
    except (ValueError, OverflowError):
        os.close(fd)
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    length = end - start + 1
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(length), "ETag": etag,
               "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    if request.method == "HEAD":
        os.close(fd)
        return Response(status_code=code, headers=headers, media_type=media_type)
    try:
        return FdResponse(fd, start, length, status_code=code, headers=headers, media_type=media_type)
    except Exception:
        os.close(fd)
        raise
