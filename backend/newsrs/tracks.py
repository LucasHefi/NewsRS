"""Read-only access to verified locally generated WAV artifacts."""
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.lyrics import _current, _source_is_confirmed
from newsrs.models import ArticleRevision, GenerationJob, LyricDocument, LyricRevision, MusicArtifact

router = APIRouter(prefix="/api/v1/tracks", tags=["tracks"])


def _canonical(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _open_artifact(artifact: MusicArtifact) -> int:
    directory = default_database_path().parent / "music-artifacts"
    try:
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            directory_info = os.fstat(directory_fd)
            if directory_info.st_uid != os.getuid() or directory_info.st_mode & 0o077:
                raise HTTPException(status_code=409, detail="Složka skladeb není bezpečně dostupná.")
            fd = os.open(f"{artifact.id}.wav", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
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
        digest = sha256()
        while chunk := os.read(fd, 1024 * 1024):
            digest.update(chunk)
        after = os.fstat(fd)
        if (digest.hexdigest() != artifact.sha256 or
            (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise HTTPException(status_code=409, detail="Zvukový soubor se změnil nebo je poškozený.")
        return fd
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


@router.get("")
def list_tracks(limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000),
                session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN"))
    rows = session.execute(select(MusicArtifact, GenerationJob, LyricRevision, LyricDocument, ArticleRevision)
        .join(GenerationJob, GenerationJob.id == MusicArtifact.job_id)
        .join(LyricRevision, LyricRevision.id == GenerationJob.lyric_revision_id)
        .join(LyricDocument, LyricDocument.id == LyricRevision.document_id)
        .join(ArticleRevision, ArticleRevision.id == LyricDocument.article_revision_id)
        .where(GenerationJob.status == "succeeded", GenerationJob.result_id == MusicArtifact.id)
        .order_by(MusicArtifact.created_at.desc(), MusicArtifact.id).offset(offset).limit(limit))
    result = []
    for artifact, job, lyric, document, article in rows:
        path = default_database_path().parent / "music-artifacts" / f"{artifact.id}.wav"
        try:
            info = path.lstat()
            present = stat.S_ISREG(info.st_mode) and info.st_size == artifact.size_bytes
        except OSError:
            present = False
        result.append({"id": artifact.id, "title": lyric.title, "model": job.model, "status": "draft",
                       "duration_seconds": artifact.frames / artifact.sample_rate, "created_at": artifact.created_at,
                       "source_title": document.source_title, "article_title": article.title, "file_present": present,
                       "source_current": _source_is_confirmed(session, article),
                       "lyric_current": _current(session, document.id).id == lyric.id and lyric.status == "approved"})
    return result


@router.api_route("/{artifact_id}/audio", methods=["GET", "HEAD"])
def stream_track(artifact_id: str, request: Request, session: Session = Depends(session_for_request)):
    if not _canonical(artifact_id):
        raise HTTPException(status_code=404, detail="Skladba nebyla nalezena.")
    artifact = session.get(MusicArtifact, artifact_id)
    if artifact is None:
        raise HTTPException(status_code=404, detail="Skladba nebyla nalezena.")
    job = session.get(GenerationJob, artifact.job_id)
    if job is None or job.status != "succeeded" or job.result_id != artifact.id:
        raise HTTPException(status_code=404, detail="Skladba nebyla nalezena.")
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
