"""Revision-fenced playlist editing and checked access to playable entries."""
import json
import ipaddress
import math
import os
import wave
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from newsrs.db import default_database_path
from newsrs.feeds import session_for_request
from newsrs.lyrics import _current, _document_sources_confirmed, _source_is_confirmed
from newsrs.models import (Article, MusicStyleRevision, ArticleRevision, GenerationJob, LyricDocument, LyricDocumentSource, LyricRevision, MusicArtifact,
                           PlaylistEntry, PlaylistEvent, PlaylistAgentEvent, PlaylistRules, PlaylistState, TrackDecision)
from newsrs.music_encoding import audio_name
from newsrs.tracks import _artifact_present, _canonical, _latest_decision, _open_artifact, _track, stream_track

router = APIRouter(prefix="/api/v1/playlist", tags=["playlist"])
MAX_ENTRIES = 1000


class ExpectedRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)


class AddEntry(ExpectedRevision):
    artifact_id: str = Field(min_length=36, max_length=36)


class Reorder(ExpectedRevision):
    entry_ids: list[str] = Field(max_length=1000)


class RulesInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    repeat: bool
    skip_invalid: bool
    auto_add_approved: bool | None = None
    expected_revision: int = Field(ge=0, le=2_147_483_646)

    @model_validator(mode='before')
    @classmethod
    def no_explicit_null(cls, value):
        if isinstance(value, dict) and 'auto_add_approved' in value and value['auto_add_approved'] is None:
            raise ValueError('Automatické přidávání musí být zapnuté nebo vypnuté.')
        return value


def _state(session: Session, expected: int | None = None):
    state = session.get(PlaylistState, "main")
    if state is None:
        raise HTTPException(503, "Playlist zatím není připraven. Spusťte databázové migrace.")
    if expected is not None and state.revision != expected:
        raise HTTPException(409, "Playlist se mezitím změnil; obnovte jej.")
    return state


def _entries(session: Session):
    return list(session.scalars(select(PlaylistEntry).order_by(PlaylistEntry.position)))


def _valid_source(session: Session, job: GenerationJob) -> tuple[bool, bool]:
    lyric = session.get(LyricRevision, job.lyric_revision_id)
    document = session.get(LyricDocument, lyric.document_id)
    article = session.get(ArticleRevision, document.article_revision_id)
    source_current = _document_sources_confirmed(session, document)
    if job.engine == 'vst3':
        from newsrs.vst3_chain import approved_depth
        source_current = bool(source_current and approved_depth(session, job, _latest_decision) is not None)
    return source_current, _current(session, document.id).id == lyric.id and lyric.status == "approved"


def _file_present(artifact: MusicArtifact) -> bool:
    return _artifact_present(artifact)


def _view(session: Session, state: PlaylistState, limit: int | None = None, after: str | None = None):
    entries = []
    all_entries = _entries(session)
    found = True
    if after is not None:
        current = next((index for index, entry in enumerate(all_entries) if entry.id == after), None)
        found = current is not None
        all_entries = all_entries[current + 1:] if current is not None else []
    selected = all_entries if limit is None else all_entries[:limit]
    tracks = {}; decisions = {}
    # Limit IN lists for SQLite builds with a lower bound on parameters.
    ids = [entry.artifact_id for entry in selected]
    for start in range(0, len(ids), 400):
        batch = ids[start:start + 400]
        tracks.update({artifact.id: (artifact, job) for artifact, job in session.execute(
            select(MusicArtifact, GenerationJob).join(GenerationJob, GenerationJob.id == MusicArtifact.job_id)
            .where(MusicArtifact.id.in_(batch)))})
        latest = (select(TrackDecision.artifact_id.label('artifact_id'), func.max(TrackDecision.sequence).label('sequence'))
                  .where(TrackDecision.artifact_id.in_(batch)).group_by(TrackDecision.artifact_id).subquery())
        decisions.update({decision.artifact_id: decision for decision in session.scalars(
            select(TrackDecision).join(latest, (TrackDecision.artifact_id == latest.c.artifact_id) & (TrackDecision.sequence == latest.c.sequence)))})
    # A transaction gives every entry the same database snapshot. Common lyric
    # sources can therefore be checked once, but VST3 chains depend on each job.
    lyric_context = {}; validity = {}; source_checks = {}; extra_sources = {}; current_revisions = {}
    # Read independent lyric contexts in bounded batches while holding the same
    # transaction snapshot. A source decision can be shared by many documents.
    lyric_ids = list({job.lyric_revision_id for _, job in tracks.values()})
    lyric_rows = {}
    for start in range(0, len(lyric_ids), 400):
        batch = lyric_ids[start:start + 400]
        lyric_rows.update({row.id: row for row in session.scalars(select(LyricRevision).where(LyricRevision.id.in_(batch)))})
    document_ids = list({row.document_id for row in lyric_rows.values()})
    documents = {}
    for start in range(0, len(document_ids), 400):
        batch = document_ids[start:start + 400]
        documents.update({row.id: row for row in session.scalars(select(LyricDocument).where(LyricDocument.id.in_(batch)))})
        for row in session.scalars(select(LyricDocumentSource).where(LyricDocumentSource.document_id.in_(batch))):
            extra_sources.setdefault(row.document_id, []).append(row)
        newest = (select(LyricRevision.document_id.label('document_id'),func.max(LyricRevision.sequence).label('sequence'))
                  .where(LyricRevision.document_id.in_(batch)).group_by(LyricRevision.document_id).subquery())
        current_revisions.update({row.document_id: row for row in session.scalars(select(LyricRevision).join(
            newest,(LyricRevision.document_id==newest.c.document_id)&(LyricRevision.sequence==newest.c.sequence)))})
    source_ids = {doc.article_revision_id for doc in documents.values()}
    source_ids.update(item.article_revision_id for rows in extra_sources.values() for item in rows)
    source_rows = {}
    source_list = list(source_ids)
    for start in range(0,len(source_list),400):
        source_rows.update({row.id:row for row in session.scalars(select(ArticleRevision).where(ArticleRevision.id.in_(source_list[start:start+400])))})
    images = {}
    article_ids = list({row.article_id for row in source_rows.values()})
    for start in range(0, len(article_ids), 400):
        images.update(session.execute(select(Article.id, Article.image_url).where(
            Article.id.in_(article_ids[start:start + 400]))).all())
    styles = {}
    style_ids = list({job.style_revision_id for _, job in tracks.values() if job.style_revision_id})
    for start in range(0, len(style_ids), 400):
        styles.update(session.execute(select(MusicStyleRevision.id, MusicStyleRevision.name).where(
            MusicStyleRevision.id.in_(style_ids[start:start + 400]))).all())

    def source_confirmed(revision_id, selection_id):
        key = (revision_id, selection_id)
        if key not in source_checks:
            source_checks[key] = _source_is_confirmed(session, source_rows.get(revision_id), selection_id)
        return source_checks[key]
    for entry in selected:
        pair = tracks.get(entry.artifact_id)
        if not _canonical(entry.artifact_id) or pair is None or pair[1].status != 'succeeded' or pair[1].result_id != pair[0].id:
            raise HTTPException(status_code=404, detail='Skladba nebyla nalezena.')
        artifact, job = pair
        if job.lyric_revision_id not in lyric_context:
            lyric = lyric_rows[job.lyric_revision_id]
            document = documents[lyric.document_id]
            article = source_rows[document.article_revision_id]
            lyric_context[job.lyric_revision_id] = (lyric, document, article)
        lyric, document, article = lyric_context[job.lyric_revision_id]
        decision = decisions.get(artifact.id)
        key = ('job', job.id) if job.engine == 'vst3' else ('lyric', job.lyric_revision_id)
        if key not in validity:
            if job.engine == 'vst3':
                validity[key] = _valid_source(session, job)
            else:
                current = current_revisions.get(document.id)
                if current is None: raise HTTPException(status_code=409, detail='Text nemá žádné znění.')
                source_current = source_confirmed(document.article_revision_id, document.selection_decision_id) and all(
                    source_confirmed(item.article_revision_id,item.selection_decision_id) for item in extra_sources.get(document.id,()))
                validity[key] = (source_current,current.id == lyric.id and lyric.status == 'approved')
        source_current, lyric_current = validity[key]
        present = _file_present(artifact)
        entries.append({"id": entry.id, "artifact_id": artifact.id, "title": lyric.title,
                        "image_url": f"/api/v1/articles/{article.article_id}/cover" if images.get(article.article_id) else None,
                        "style_name": styles.get(job.style_revision_id),
                        "source_title": document.source_title, "article_title": article.title,
                        "duration_seconds": artifact.frames / artifact.sample_rate,
                        "approved": bool(decision and decision.decision == "approved"),
                        "source_current": source_current, "lyric_current": lyric_current, "file_present": present})
    result = {"revision": state.revision, "entries": entries}
    if limit is not None:
        result["total"] = len(all_entries)
        result["current_found"] = found
    return result


def _record(session: Session, state: PlaylistState, action: Literal["added", "removed", "reordered"], artifact_id: str | None,
            origin: Literal['manual', 'approval'] = 'manual', *, agent: bool = False):
    session.flush()
    order = [{"entry_id": e.id, "artifact_id": e.artifact_id} for e in _entries(session)]
    state.revision += 1
    event = PlaylistEvent(revision=state.revision, action=action, artifact_id=artifact_id,
                          order_json=json.dumps(order, separators=(",", ":")), origin=origin)
    session.add(event)
    session.flush()
    if agent:
        session.add(PlaylistAgentEvent(event_id=event.id))
        session.flush()


@router.get("")
def get_playlist(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text("BEGIN"))
    return _view(session, _state(session))


@router.get('/rules')
def get_rules(response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    rules = session.get(PlaylistRules, 'main')
    return {'repeat': bool(rules.repeat) if rules else False,
            'skip_invalid': bool(rules.skip_invalid) if rules else False,
            'auto_add_approved': bool(rules.auto_add_approved) if rules else False,
            'revision': rules.revision if rules else 0}


@router.put('/rules')
def put_rules(data: RulesInput, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    rules = session.get(PlaylistRules, 'main')
    revision = rules.revision if rules else 0
    if revision != data.expected_revision:
        raise HTTPException(409, 'Pravidla se mezitím změnila; načtěte je znovu.',
                            headers={'Cache-Control': 'no-store'})
    auto_add = data.auto_add_approved if data.auto_add_approved is not None else bool(rules.auto_add_approved) if rules else False
    if rules is None:
        rules = PlaylistRules(id='main', repeat=data.repeat, skip_invalid=data.skip_invalid, auto_add_approved=auto_add, revision=1)
        session.add(rules)
    else:
        rules.repeat = data.repeat
        rules.skip_invalid = data.skip_invalid
        rules.auto_add_approved = auto_add
        rules.revision += 1
    result = {'repeat': data.repeat, 'skip_invalid': data.skip_invalid, 'auto_add_approved': auto_add, 'revision': revision + 1}
    session.commit()
    return result


@router.get("/preview")
def preview_playlist(response: Response, limit: int = Query(default=3, ge=1, le=10), after: str | None = Query(default=None, max_length=36),
                     session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    if after is not None and not _canonical(after):
        raise HTTPException(422, "Neplatný identifikátor přehrávané položky.")
    session.execute(text("BEGIN"))
    return _view(session, _state(session), limit, after)


@router.get('/local.m3u')
def local_playlist(request: Request, session: Session = Depends(session_for_request)):
    # This development-only bridge is not remote authentication. Force every
    # generated URL to numeric IPv4 loopback and never trust a supplied host.
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else '')
        port = request.url.port or 80
    except ValueError:
        raise HTTPException(400, 'Místní adresu playlistu nelze určit.') from None
    if not peer.is_loopback or request.url.scheme != 'http' or not 1 <= port <= 65535:
        raise HTTPException(403, 'Tento playlist je dostupný pouze místně přes HTTP.')
    body, _, _ = checked_local_m3u(session, port)
    session.rollback()
    return Response(body, media_type='audio/x-mpegurl', headers={
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
        'Cross-Origin-Resource-Policy': 'same-origin', 'Content-Security-Policy': "default-src 'none'; sandbox",
    })


def checked_local_m3u(session: Session, port: int):
    """Build the same checked loopback playlist for UI and scoped agent access."""
    session.execute(text('BEGIN'))
    view = _view(session, _state(session))
    if not view['entries']:
        raise HTTPException(409, 'Playlist je prázdný.')
    if any(not _canonical(entry['id']) or not math.isfinite(entry['duration_seconds']) or entry['duration_seconds'] <= 0
           or not all(entry[key] for key in ('approved', 'source_current', 'lyric_current', 'file_present')) for entry in view['entries']):
        raise HTTPException(409, 'Některá položka vyžaduje kontrolu. Ověřte celý playlist.')
    lines = ['#EXTM3U']
    for index, entry in enumerate(view['entries'], 1):
        # Metadata and URLs from RSS or titles never enter the control file.
        lines.extend((f"#EXTINF:{math.ceil(entry['duration_seconds'])},NewsRS {index}",
                      f"http://127.0.0.1:{port}/api/v1/playlist/entries/{entry['id']}/audio"))
    return ('\n'.join(lines)+'\n').encode('utf-8'),view['revision'],len(view['entries'])


@router.get("/entries/{entry_id}/lyric")
def playlist_lyric(entry_id: str, response: Response, session: Session = Depends(session_for_request)):
    """Return only the approved lyric revision attached to this playlist entry."""
    response.headers['Cache-Control'] = 'private, no-store'
    if not _canonical(entry_id):
        raise HTTPException(404, "Položka nebyla nalezena.")
    session.execute(text("BEGIN"))
    entry = session.get(PlaylistEntry, entry_id)
    if entry is None:
        raise HTTPException(404, "Položka v playlistu nebyla nalezena.")
    artifact, job = _track(session, entry.artifact_id)
    decision = _latest_decision(session, artifact.id)
    source_current, lyric_current = _valid_source(session, job)
    if not decision or decision.decision != 'approved' or not source_current or not lyric_current:
        raise HTTPException(409, "Skladba, její text nebo zdroj již nejsou aktuálně schválené.")
    lyric = session.get(LyricRevision, job.lyric_revision_id)
    return {'entry_id': entry.id, 'artifact_id': artifact.id, 'revision_id': lyric.id,
            'sequence': lyric.sequence, 'title': lyric.title, 'body': lyric.body}


@router.api_route("/entries/{entry_id}/audio", methods=["GET", "HEAD"])
def playlist_audio(entry_id: str, request: Request, session: Session = Depends(session_for_request)):
    if not _canonical(entry_id):
        raise HTTPException(404, "Položka nebyla nalezena.")
    session.execute(text("BEGIN"))
    entry = session.get(PlaylistEntry, entry_id)
    if entry is None:
        raise HTTPException(404, "Položka v playlistu nebyla nalezena.")
    artifact, job = _track(session, entry.artifact_id)
    decision = _latest_decision(session, artifact.id)
    source_current, lyric_current = _valid_source(session, job)
    if not decision or decision.decision != "approved" or not source_current or not lyric_current:
        raise HTTPException(409, "Skladba, její text nebo zdroj již nejsou aktuálně schválené.")
    # This also verifies the bytes and implements bounded HTTP range requests.
    response = stream_track(artifact.id, request, session)
    # The opened descriptor owns the response; release the SQLite snapshot
    # before streaming so a slow listener does not pin the WAL indefinitely.
    session.rollback()
    return response


@router.get('/entries/{entry_id}/envelope')
def playlist_envelope(entry_id: str, response: Response, session: Session = Depends(session_for_request)):
    from newsrs.audio_envelope import envelope
    from newsrs.db import default_database_path

    response.headers['Cache-Control'] = 'private, no-store'
    if not _canonical(entry_id):
        raise HTTPException(404, 'Položka nebyla nalezena.')
    session.execute(text('BEGIN'))
    entry = session.get(PlaylistEntry, entry_id)
    if entry is None:
        raise HTTPException(404, 'Položka v playlistu nebyla nalezena.')
    artifact, job = _track(session, entry.artifact_id)
    decision = _latest_decision(session, artifact.id)
    source_current, lyric_current = _valid_source(session, job)
    if not decision or decision.decision != 'approved' or not source_current or not lyric_current:
        raise HTTPException(409, 'Skladba, její text nebo zdroj již nejsou aktuálně schválené.')
    fd, signature = _open_artifact(artifact, with_signature=True)
    signature = (*signature, artifact.sha256, 1)
    audio_format = artifact.audio_format
    identity = (artifact.id, artifact.sha256, artifact.size_bytes, artifact.audio_format)
    session.rollback()
    try:
        peaks = envelope(fd, signature, audio_format, default_database_path().parent / '.audio-envelope-cache')
        # Decoding can take long enough for the playlist or approval to change.
        # Recheck the current entry and pathname before returning derived data.
        session.execute(text('BEGIN'))
        current = session.get(PlaylistEntry, entry_id)
        if current is None or current.artifact_id != identity[0]:
            raise HTTPException(409, 'Položka playlistu se během načítání změnila.')
        latest, job = _track(session, current.artifact_id)
        decision = _latest_decision(session, latest.id)
        source_current, lyric_current = _valid_source(session, job)
        if ((latest.id, latest.sha256, latest.size_bytes, latest.audio_format) != identity or not decision
                or decision.decision != 'approved' or not source_current or not lyric_current):
            raise HTTPException(409, 'Skladba, její text nebo zdroj již nejsou aktuálně schválené.')
        check_fd, check_signature = _open_artifact(latest, with_signature=True)
        try:
            if check_signature != signature[:5]:
                raise HTTPException(409, 'Zvukový soubor se během načítání změnil.')
        finally:
            os.close(check_fd)
        return {'entry_id': entry_id, 'peaks': peaks}
    except (OSError, EOFError, wave.Error):
        raise HTTPException(409, 'Obálku zvuku nelze načíst.') from None
    finally:
        session.rollback()
        os.close(fd)


@router.post("/entries", status_code=201)
def add_entry(data: AddEntry, session: Session = Depends(session_for_request)):
    return _add_entry(data, session, agent=False)


def _add_entry(data: AddEntry, session: Session, *, agent: bool):
    artifact, _ = _track(session, data.artifact_id)
    file_metadata = (artifact.id, artifact.sha256, artifact.size_bytes)
    fd = _open_artifact(artifact)
    try:
        before = os.fstat(fd)
        session.rollback()
        session.execute(text("BEGIN IMMEDIATE"))
        if agent:
            from newsrs.agent_playlist_changes import require_direct
            require_direct(session)
        state = _state(session, data.expected_revision)
        artifact, job = _track(session, data.artifact_id)
        if (artifact.id, artifact.sha256, artifact.size_bytes) != file_metadata:
            raise HTTPException(409, "Záznam skladby se mezitím změnil.")
        decision = _latest_decision(session, artifact.id)
        source_current, lyric_current = _valid_source(session, job)
        if not decision or decision.decision != "approved" or not source_current or not lyric_current:
            raise HTTPException(409, "Skladba, její text nebo zdroj nejsou aktuálně schválené.")
        try:
            path_info = (default_database_path().parent / "music-artifacts" / audio_name(artifact.id, artifact.audio_format)).lstat()
        except OSError:
            raise HTTPException(409, "Zvukový soubor již není dostupný.") from None
        after = os.fstat(fd)
        if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            or (after.st_dev, after.st_ino) != (path_info.st_dev, path_info.st_ino)):
            raise HTTPException(409, "Zvukový soubor se během kontroly změnil.")
        entries = _entries(session)
        if len(entries) >= MAX_ENTRIES:
            raise HTTPException(409, "Playlist má maximální počet 1 000 skladeb.")
        if any(entry.artifact_id == artifact.id for entry in entries):
            raise HTTPException(409, "Skladba už v playlistu je.")
        session.add(PlaylistEntry(artifact_id=artifact.id, position=entries[-1].position + 1 if entries else 0))
        _record(session, state, "added", artifact.id, agent=agent)
        result = _view(session, state)
        session.commit()
        return result
    finally:
        os.close(fd)


@router.post("/entries/{entry_id}/remove")
def remove_entry(entry_id: str, data: ExpectedRevision, session: Session = Depends(session_for_request)):
    return _remove_entry(entry_id, data, session, agent=False)


def _remove_entry(entry_id: str, data: ExpectedRevision, session: Session, *, agent: bool):
    if not _canonical(entry_id):
        raise HTTPException(404, "Položka nebyla nalezena.")
    session.execute(text("BEGIN IMMEDIATE"))
    if agent:
        from newsrs.agent_playlist_changes import require_direct
        require_direct(session)
    state = _state(session, data.expected_revision)
    entry = session.get(PlaylistEntry, entry_id)
    if entry is None:
        raise HTTPException(404, "Položka nebyla nalezena.")
    artifact_id = entry.artifact_id
    session.delete(entry)
    _record(session, state, "removed", artifact_id, agent=agent)
    result = _view(session, state)
    session.commit()
    return result


@router.put("/order")
def reorder(data: Reorder, session: Session = Depends(session_for_request)):
    return _reorder(data, session, agent=False)


def _reorder(data: Reorder, session: Session, *, agent: bool):
    session.execute(text("BEGIN IMMEDIATE"))
    if agent:
        from newsrs.agent_playlist_changes import require_direct
        require_direct(session)
    state = _state(session, data.expected_revision)
    entries = _entries(session)
    existing = {entry.id: entry for entry in entries}
    if len(data.entry_ids) != len(existing) or len(set(data.entry_ids)) != len(existing) or set(data.entry_ids) != set(existing):
        raise HTTPException(409, "Pořadí musí obsahovat právě všechny aktuální položky.")
    if data.entry_ids != [entry.id for entry in entries]:
        # Move all rows above the current maximum before assigning new positions.
        base = (entries[-1].position + 1) if entries else 0
        for index, entry in enumerate(entries):
            entry.position = base + index
        session.flush()
        for index, entry_id in enumerate(data.entry_ids):
            existing[entry_id].position = index
        _record(session, state, "reordered", None, agent=agent)
    result = _view(session, state)
    session.commit()
    return result
