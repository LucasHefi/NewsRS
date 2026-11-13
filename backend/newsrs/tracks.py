"""Verified WAV artifacts and explicit, versioned editorial decisions."""
from hashlib import sha256
from collections import OrderedDict
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from uuid import UUID
from typing import Literal
from threading import BoundedSemaphore, Lock

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.vst3_parameters import decode_parameters
from newsrs.feeds import session_for_request
from newsrs.lyrics import _current, _document_sources_confirmed
from newsrs.models import ArticleRevision, GenerationJob, GenerationJobEvent, LyricDocument, LyricRevision, MusicArtifact, PlaylistEntry, PlaylistRules, TrackAgentDecision, TrackDecision, Vst3Derivation

router = APIRouter(prefix="/api/v1/tracks", tags=["tracks"])
_verified_files: OrderedDict[tuple, None] = OrderedDict()
_verified_lock = Lock()
_download_slots = BoundedSemaphore(2)
_MAX_DOWNLOAD = 512 * 1024 * 1024


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approved", "rejected", "draft"]
    expected_sequence: int = Field(ge=0, le=1000000)


def _track(session: Session, artifact_id: str):
    if not _canonical(artifact_id):
        raise HTTPException(status_code=404, detail="Skladba nebyla nalezena.")
    artifact = session.get(MusicArtifact, artifact_id)
    if artifact is None:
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
                fd = open_existing_regular_file(directory / f'{artifact.id}.wav')
        else:
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info = os.fstat(directory_fd)
                if info.st_uid != os.getuid() or info.st_mode & 0o077:
                    return False
                fd = os.open(f'{artifact.id}.wav', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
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
                fd = open_existing_regular_file(directory / f'{artifact.id}.wav')
        else:
            directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                directory_info = os.fstat(directory_fd)
                if directory_info.st_uid != os.getuid() or directory_info.st_mode & 0o077:
                    raise HTTPException(status_code=409, detail="Složka skladeb není bezpečně dostupná.")
                # Inspect unusual files without waiting for a writer on a FIFO.
                fd = os.open(f"{artifact.id}.wav", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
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
    def __init__(self, fd: int, start: int, length: int, *, status_code: int, headers: dict[str, str]):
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
        super().__init__(chunks(), status_code=status_code, headers=headers, media_type="audio/wav")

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
                   'Content-Disposition': f'attachment; filename="newsrs-{artifact_id}.wav"',
                   'X-Content-Type-Options': 'nosniff', 'ETag': f'"{artifact.sha256}"'}
        response = DownloadResponse(output_fd, 0, artifact.size_bytes, status_code=200, headers=headers)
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
                session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text("BEGIN"))
    query = (select(MusicArtifact, GenerationJob, LyricRevision, LyricDocument, ArticleRevision)
        .join(GenerationJob, GenerationJob.id == MusicArtifact.job_id)
        .join(LyricRevision, LyricRevision.id == GenerationJob.lyric_revision_id)
        .join(LyricDocument, LyricDocument.id == LyricRevision.document_id)
        .join(ArticleRevision, ArticleRevision.id == LyricDocument.article_revision_id)
        .where(GenerationJob.status == "succeeded", GenerationJob.result_id == MusicArtifact.id))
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
    query = query.order_by(MusicArtifact.created_at.desc(), MusicArtifact.id)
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
                       "requested_duration_seconds": job.duration_seconds if job.engine != 'vst3' else None,
                       "created_at": artifact.created_at,
                       "source_title": document.source_title, "article_title": article.title, "file_present": present,
                       "source_current": source_current, "lyric_current": lyric_current,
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
def decide_track(artifact_id: str, data: DecisionInput, session: Session = Depends(session_for_request)):
    return _decide_track(artifact_id, data, session)


def _decide_track(artifact_id: str, data: DecisionInput, session: Session, *, agent: bool = False, expected_sha256: str | None = None, review_id: str | None = None, submit_request: bool = False):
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
                path_info = (default_database_path().parent / "music-artifacts" / f"{artifact.id}.wav").lstat()
            except OSError:
                raise HTTPException(status_code=409, detail="Zvukový soubor již není dostupný.") from None
            if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                or (after.st_dev, after.st_ino) != (path_info.st_dev, path_info.st_ino)):
                raise HTTPException(status_code=409, detail="Zvukový soubor se během kontroly změnil.")
        decision = TrackDecision(artifact_id=artifact.id, sequence=sequence + 1, decision=data.decision)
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
        return {"sequence": decision.sequence, "decision": decision.decision, "created_at": decision.created_at,
                "playlist_result": playlist_result}
    finally:
        if fd is not None:
            os.close(fd)


@router.api_route("/{artifact_id}/audio", methods=["GET", "HEAD"])
def stream_track(artifact_id: str, request: Request, session: Session = Depends(session_for_request)):
    artifact, _ = _track(session, artifact_id)
    fd = _open_artifact(artifact)
    etag = f'"{artifact.sha256}"'
    value = request.headers.get("range")
    if request.headers.get("if-range") not in (None, etag):
        value = None
    try:
        start, end, code = _range(value, artifact.size_bytes)
    except (ValueError, OverflowError):
        os.close(fd)
        return Response(status_code=416, headers={"Content-Range": f"bytes */{artifact.size_bytes}"})
    length = end - start + 1
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(length), "ETag": etag,
               "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if code == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{artifact.size_bytes}"
    if request.method == "HEAD":
        os.close(fd)
        return Response(status_code=code, headers=headers, media_type="audio/wav")
    try:
        return FdResponse(fd, start, length, status_code=code, headers=headers)
    except Exception:
        os.close(fd)
        raise
