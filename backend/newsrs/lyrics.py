"""Manual lyrics, explicit approval, and immutable source-linked revisions."""
from datetime import datetime
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import exists, func, or_, select, text
from sqlalchemy.orm import Session

from newsrs.article_revisions import latest_revision
from newsrs.feeds import session_for_request
from newsrs.models import (Article, ArticleDecision, ArticleRevision, Feed, GenerationJob, LyricDocument,
                           LyricDocumentSource, LyricGeneration, LyricRevision, LyricAgentRevision, PluginGeneration, PromptRevision, utc_now)
from newsrs.prompts import clean_text
from newsrs.source_selection import AdditionalSource, ensure_distinct_sources

router = APIRouter(prefix="/api/v1/lyrics", tags=["lyrics"])


class LyricCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    article_id: str = Field(min_length=1, max_length=36)
    article_revision_id: str = Field(min_length=1, max_length=36)
    additional_sources: list[AdditionalSource] = Field(default_factory=list, max_length=9)
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)
    _clean = field_validator("title", "body")(clean_text)

    @model_validator(mode="after")
    def unique_sources(self):
        ensure_distinct_sources(self.article_id, self.article_revision_id, self.additional_sources)
        return self


class LyricEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision_id: str = Field(min_length=1, max_length=36)
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)
    _clean = field_validator("title", "body")(clean_text)


class ApproveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision_id: str = Field(min_length=1, max_length=36)


class LyricRevisionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    sequence: int
    title: str
    body: str
    status: Literal["draft", "approved"]
    created_at: datetime
    editor: Literal['agent', 'unknown'] = 'unknown'


class SourceView(BaseModel):
    article_id: str
    article_revision_id: str
    selection_decision_id: str
    revision_sequence: int
    title: str
    summary: str | None
    url: str | None
    captured_at: datetime
    inferred: bool
    feed_title: str
    feed_url: str
    confirmed_current: bool


class GenerationProvenance(BaseModel):
    provider: Literal["local", "openai", "anthropic", "plugin"]
    prompt_revision_id: str
    prompt_name: str
    prompt_sequence: int
    model_requested: str
    model_returned: str | None
    created_at: datetime
    input_tokens: int | None
    output_tokens: int | None
    plugin_id: str | None = None
    plugin_version: str | None = None
    plugin_manifest_sha256: str | None = None
    plugin_entrypoint_sha256: str | None = None


class GenerationInputView(BaseModel):
    prompt_revision_id: str
    creation_set_revision_id: str | None = None
    system_instruction: str
    source_message: str
    output_limit: int
    timeout_seconds: int


class LyricView(BaseModel):
    id: str
    origin: Literal["manual", "local_ai", "cloud_ai", "plugin", "agent"]
    created_at: datetime
    source: SourceView
    sources: list[SourceView]
    sources_current: bool
    current: LyricRevisionView
    generation: GenerationProvenance | None


def _document(session: Session, document_id: str, *, include_deleted: bool = False) -> LyricDocument:
    document = session.get(LyricDocument, document_id)
    if document is None or (document.deleted_at is not None and not include_deleted):
        raise HTTPException(status_code=404, detail="Text nebyl nalezen.")
    return document


def _current(session: Session, document_id: str) -> LyricRevision:
    current = session.scalar(select(LyricRevision).where(LyricRevision.document_id == document_id)
                             .order_by(LyricRevision.sequence.desc()).limit(1))
    if current is None:
        raise HTTPException(status_code=409, detail="Text nemá žádné znění.")
    return current


def _revision_view(session: Session, revision: LyricRevision) -> LyricRevisionView:
    view = LyricRevisionView.model_validate(revision)
    agent_approval = session.execute(text("SELECT 1 FROM agent_lyric_review_requests WHERE result_revision_id=:id AND status='accepted' AND changed=1 LIMIT 1"), {'id': revision.id}).first()
    return view.model_copy(update={'editor': 'agent' if session.get(LyricAgentRevision, revision.id) or agent_approval else 'unknown'})


def _source_is_confirmed(session: Session, revision: ArticleRevision, selection_id: str | None = None) -> bool:
    if revision is None:
        return False
    current = latest_revision(session, revision.article_id)
    decision = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == revision.article_id)
                              .order_by(ArticleDecision.sequence.desc()).limit(1))
    if not (current and current.id == revision.id and decision and decision.decision == "selected"
            and decision.revision_id == revision.id):
        return False
    if selection_id is None:
        return True
    selected = session.get(ArticleDecision, selection_id)
    if (selected is None or selected.article_id != revision.article_id or selected.revision_id != revision.id
            or selected.decision != 'selected' or type(selected.sequence) is not int or selected.sequence < 1):
        return False
    # A later rejection/deferment revokes this provenance even if the same
    # revision was selected again before the next poll. A selected→selected
    # change (e.g. manual confirmation of an automatic decision) is harmless.
    revoked = session.scalar(select(ArticleDecision.id).where(ArticleDecision.article_id == revision.article_id,
        ArticleDecision.sequence > selected.sequence, ArticleDecision.decision != 'selected').limit(1))
    return revoked is None


def _selected_additional_sources(session: Session, inputs: list[AdditionalSource]):
    """Resolve all source versions under the caller's write transaction."""
    result = []
    for item in inputs:
        article = session.get(Article, item.article_id)
        revision = session.get(ArticleRevision, item.article_revision_id)
        if article is None or revision is None or revision.article_id != article.id or not _source_is_confirmed(session, revision):
            raise HTTPException(status_code=409, detail="Některá zpráva se změnila nebo již není vybraná. Obnovte seznam.")
        decision = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article.id)
                                  .order_by(ArticleDecision.sequence.desc()).limit(1))
        feed = session.get(Feed, article.feed_id)
        result.append((revision, decision, feed.title, feed.url))
    return result


def _document_sources_confirmed(session: Session, document: LyricDocument) -> bool:
    if not _source_is_confirmed(session, session.get(ArticleRevision, document.article_revision_id), document.selection_decision_id):
        return False
    extras = session.scalars(select(LyricDocumentSource).where(LyricDocumentSource.document_id == document.id))
    return all(_source_is_confirmed(session, session.get(ArticleRevision, item.article_revision_id), item.selection_decision_id) for item in extras)


def _view(session: Session, document: LyricDocument) -> LyricView:
    source = session.get(ArticleRevision, document.article_revision_id)
    generation = session.scalar(select(LyricGeneration).where(LyricGeneration.document_id == document.id))
    provenance = None
    plugin = session.get(PluginGeneration, generation.id) if generation else None
    if generation:
        prompt = session.get(PromptRevision, generation.prompt_revision_id)
        provenance = GenerationProvenance(provider='plugin' if plugin else generation.provider, prompt_revision_id=prompt.id, prompt_name=generation.prompt_name,
            prompt_sequence=prompt.sequence, model_requested=generation.model_requested,
            model_returned=generation.model_returned, created_at=generation.created_at,
            input_tokens=generation.input_tokens, output_tokens=generation.output_tokens,
            plugin_id=plugin.plugin_id if plugin else None, plugin_version=plugin.plugin_version if plugin else None,
            plugin_manifest_sha256=plugin.manifest_sha256 if plugin else None,
            plugin_entrypoint_sha256=plugin.entrypoint_sha256 if plugin else None)
    first = session.scalar(select(LyricRevision).where(LyricRevision.document_id == document.id, LyricRevision.sequence == 1))
    agent_created = bool(first and session.get(LyricAgentRevision, first.id))
    origin = 'plugin' if plugin else "cloud_ai" if generation and generation.provider != "local" else 'agent' if agent_created else document.origin
    primary = SourceView(article_id=source.article_id, article_revision_id=source.id,
            selection_decision_id=document.selection_decision_id,
            revision_sequence=source.sequence, title=source.title, summary=source.summary, url=source.url,
            captured_at=source.captured_at, inferred=source.inferred, feed_title=document.source_title,
            feed_url=document.source_url, confirmed_current=_source_is_confirmed(session, source, document.selection_decision_id))
    sources = [primary]
    extras = session.scalars(select(LyricDocumentSource).where(LyricDocumentSource.document_id == document.id)
                             .order_by(LyricDocumentSource.position))
    for item in extras:
        revision = session.get(ArticleRevision, item.article_revision_id)
        sources.append(SourceView(article_id=revision.article_id, article_revision_id=revision.id,
            selection_decision_id=item.selection_decision_id, revision_sequence=revision.sequence,
            title=revision.title, summary=revision.summary, url=revision.url, captured_at=revision.captured_at,
            inferred=revision.inferred, feed_title=item.source_title, feed_url=item.source_url,
            confirmed_current=_source_is_confirmed(session, revision, item.selection_decision_id)))
    return LyricView(id=document.id, origin=origin, created_at=document.created_at, generation=provenance,
        source=primary, sources=sources, sources_current=all(item.confirmed_current for item in sources),
        current=_revision_view(session, _current(session, document.id)))


@router.get("", response_model=list[LyricView])
def list_lyrics(limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000),
                source_article_id: str | None = Query(default=None, min_length=1, max_length=36),
                status: Literal['draft', 'approved'] | None = None,
                q: str | None = Query(default=None, max_length=200),
                sources_current: bool = False,
                session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN"))
    query = select(LyricDocument).where(LyricDocument.deleted_at.is_(None))
    if status is not None or (q and q.strip()):
        current_id = (select(LyricRevision.id).where(LyricRevision.document_id == LyricDocument.id)
                      .order_by(LyricRevision.sequence.desc()).limit(1).correlate(LyricDocument).scalar_subquery())
        query = query.join(LyricRevision, LyricRevision.id == current_id)
        if status is not None:
            query = query.where(LyricRevision.status == status)
        if q and q.strip():
            query = query.where(func.newsrs_casefold(LyricRevision.title).contains(q.strip().casefold(), autoescape=True))
    if source_article_id is not None:
        # Match every captured revision of the article, as primary or additional
        # source. Historic documents must remain discoverable when RSS changes.
        revisions = select(ArticleRevision.id).where(ArticleRevision.article_id == source_article_id)
        additional = exists(select(LyricDocumentSource.id).where(
            LyricDocumentSource.document_id == LyricDocument.id,
            LyricDocumentSource.article_revision_id.in_(revisions)))
        query = query.where(or_(LyricDocument.article_revision_id.in_(revisions), additional))
    query = query.order_by(LyricDocument.created_at.desc(), LyricDocument.id)
    if not sources_current:
        documents = list(session.scalars(query.offset(offset).limit(limit)))
    else:
        # Apply the same provenance check used by approval and generation before
        # pagination, in this read transaction. Keep scanning until the requested
        # page is filled rather than hiding older usable texts behind stale ones.
        documents = []
        source_checks: dict[tuple[str, str | None], bool] = {}
        def confirmed(revision_id: str, decision_id: str | None) -> bool:
            key = (revision_id, decision_id)
            if key not in source_checks:
                source_checks[key] = _source_is_confirmed(session, session.get(ArticleRevision, revision_id), decision_id)
            return source_checks[key]

        scanned = matched = 0
        while len(documents) < limit:
            batch = list(session.scalars(query.offset(scanned).limit(100)))
            if not batch:
                break
            scanned += len(batch)
            extras_by_document: dict[str, list[LyricDocumentSource]] = {document.id: [] for document in batch}
            for item in session.scalars(select(LyricDocumentSource).where(
                    LyricDocumentSource.document_id.in_(extras_by_document))):
                extras_by_document[item.document_id].append(item)
            for document in batch:
                if not confirmed(document.article_revision_id, document.selection_decision_id):
                    continue
                if not all(confirmed(item.article_revision_id, item.selection_decision_id)
                           for item in extras_by_document[document.id]):
                    continue
                if matched >= offset:
                    documents.append(document)
                    if len(documents) == limit:
                        break
                matched += 1
    return [_view(session, document) for document in documents]


@router.get("/{document_id}", response_model=LyricView)
def get_lyric(document_id: str, session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN"))
    return _view(session, _document(session, document_id))


@router.delete('/{document_id}', status_code=204)
def delete_lyric(document_id: str, data: ApproveInput, session: Session = Depends(session_for_request)):
    from newsrs import song_wizard

    session.execute(text('BEGIN IMMEDIATE'))
    document = _document(session, document_id, include_deleted=True)
    if _current(session, document_id).id != data.expected_revision_id:
        raise HTTPException(409, 'Text se mezitím změnil. Načtěte jeho aktuální znění.')
    if document.deleted_at is None:
        pending = session.scalar(select(GenerationJob.id).join(LyricRevision, LyricRevision.id == GenerationJob.lyric_revision_id)
                                 .where(LyricRevision.document_id == document_id,
                                        GenerationJob.status.in_(('queued', 'running', 'cancel_requested'))).limit(1))
        if pending:
            raise HTTPException(409, 'Text používá čekající nebo běžící hudební úloha. Nejprve ji dokončete nebo zrušte.')
        song_wizard.abandon_deleted_input(session, lyric_id=document_id)
        document.deleted_at = utc_now()
    session.commit()
    return Response(status_code=204)


@router.get("/{document_id}/generation-input", response_model=GenerationInputView)
def generation_input(document_id: str, response: Response, session: Session = Depends(session_for_request)):
    """Return the captured input on demand; manual texts have no generation."""
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text("BEGIN"))
    _document(session, document_id)
    generation = session.scalar(select(LyricGeneration).where(LyricGeneration.document_id == document_id))
    if generation is None:
        raise HTTPException(404, 'Pro tento text není uložené zadání generování.', headers={'Cache-Control': 'private, no-store'})
    return GenerationInputView(prompt_revision_id=generation.prompt_revision_id,
        creation_set_revision_id=generation.creation_set_revision_id,
        system_instruction=generation.system_instruction, source_message=generation.source_message,
        output_limit=generation.output_limit, timeout_seconds=generation.timeout_seconds)


class LocalLyricReceipt(BaseModel):
    request_id: str
    operation: Literal["create", "edit", "approve"]
    document_id: str
    expected_revision_id: str | None
    result_revision_id: str


def _local_request_id(value: str) -> str:
    try:
        if str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise HTTPException(status_code=422, detail="Neplatný identifikátor zápisu textu.")


def _local_lyric_receipt(session: Session, request_id: str):
    return session.execute(
        text("SELECT * FROM local_lyric_receipts WHERE request_id = :id"),
        {"id": _local_request_id(request_id)},
    ).mappings().first()


@router.get("/mutation-receipts/{request_id}", response_model=LocalLyricReceipt)
def local_lyric_receipt(request_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers["Cache-Control"] = "no-store"
    receipt = _local_lyric_receipt(session, request_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail="Potvrzení zápisu textu zatím není dostupné.",
                            headers={"Cache-Control": "no-store"})
    return LocalLyricReceipt.model_validate(dict(receipt))


def _local_lyric_write(session: Session, request_id: str, data: BaseModel,
                       operation: Literal["create", "edit", "approve"], document_id: str | None = None):
    request_id = _local_request_id(request_id)
    digest = sha256(data.model_dump_json().encode("utf-8")).hexdigest()
    session.execute(text("BEGIN IMMEDIATE"))
    existing = _local_lyric_receipt(session, request_id)
    if existing is not None:
        if (existing["operation"] != operation or existing["request_sha256"] != digest
                or (document_id is not None and existing["document_id"] != document_id)):
            raise HTTPException(status_code=409, detail="Identifikátor zápisu patří jiné změně textu.")
        view = _view(session, _document(session, existing["document_id"]))
        revision = session.get(LyricRevision, existing["result_revision_id"])
        view = view.model_copy(update={"current": _revision_view(session, revision)})
    else:
        if operation == "create":
            view, _, _ = _create_lyric_locked(data, session)
        elif operation == "edit":
            view, _ = _edit_lyric_locked(document_id, data, session)
        else:
            view = _approve_locked(document_id, data, session)
        session.execute(text("""INSERT INTO local_lyric_receipts
            (request_id, operation, request_sha256, document_id, expected_revision_id, result_revision_id)
            VALUES (:request_id, :operation, :digest, :document_id, :expected, :result)"""), {
                "request_id": request_id, "operation": operation, "digest": digest,
                "document_id": view.id, "expected": getattr(data, "expected_revision_id", None),
                "result": view.current.id,
            })
    session.commit()
    return view


@router.post("", response_model=LyricView, status_code=201)
def create_lyric(data: LyricCreate, session: Session = Depends(session_for_request),
                 request_id: Annotated[str | None, Header(alias="X-NewsRS-Request-ID", max_length=36)] = None):
    if request_id is not None:
        return _local_lyric_write(session, request_id, data, "create")
    result, _, _ = _create_lyric(data, session)
    return result


def _create_lyric(data: LyricCreate, session: Session, *, agent_key: str | None = None, request_sha256: str | None = None):
    session.execute(text("BEGIN IMMEDIATE"))
    result = _create_lyric_locked(data, session, agent_key=agent_key, request_sha256=request_sha256)
    session.commit()
    return result


def _create_lyric_locked(data: LyricCreate, session: Session, *, agent_key=None, request_sha256=None):
    if agent_key is not None:
        previous = session.scalar(select(LyricAgentRevision).where(LyricAgentRevision.request_key == agent_key))
        if previous:
            if previous.operation != 'create' or previous.request_sha256 != request_sha256:
                raise HTTPException(status_code=409, detail="Klíč požadavku už patří jinému návrhu.")
            revision = session.get(LyricRevision, previous.revision_id)
            if revision is None:
                raise HTTPException(status_code=409, detail="Původní návrh není dostupný.")
            result = _view(session, _document(session, revision.document_id))
            return result, revision.id, False
    article = session.get(Article, data.article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="Zpráva nebyla nalezena.")
    source = session.get(ArticleRevision, data.article_revision_id)
    if source is None or source.article_id != article.id or not _source_is_confirmed(session, source):
        raise HTTPException(status_code=409, detail="Zpráva se změnila nebo již není vybraná. Obnovte seznam zpráv.")
    decision = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article.id)
                              .order_by(ArticleDecision.sequence.desc()).limit(1))
    feed = session.get(Feed, article.feed_id)
    extras = _selected_additional_sources(session, data.additional_sources)
    document = LyricDocument(article_revision_id=source.id, selection_decision_id=decision.id,
                             source_title=feed.title, source_url=feed.url)
    session.add(document)
    session.flush()
    for position, (extra, extra_decision, title, url) in enumerate(extras, 1):
        session.add(LyricDocumentSource(document_id=document.id, position=position,
            article_revision_id=extra.id, selection_decision_id=extra_decision.id,
            source_title=title, source_url=url))
    revision = LyricRevision(document_id=document.id, sequence=1, title=data.title, body=data.body, status="draft")
    session.add(revision)
    session.flush()
    if agent_key is not None:
        session.add(LyricAgentRevision(revision_id=revision.id, operation='create', request_key=agent_key, request_sha256=request_sha256))
        session.flush()
    result = _view(session, document)
    return result, revision.id, True


@router.get("/{document_id}/revisions", response_model=list[LyricRevisionView])
def lyric_history(document_id: str, limit: int = Query(default=100, ge=1, le=200),
                  before: int | None = Query(default=None, ge=1),
                  session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN'))
    _document(session, document_id)
    query = select(LyricRevision).where(LyricRevision.document_id == document_id)
    if before is not None:
        query = query.where(LyricRevision.sequence < before)
    return [_revision_view(session, revision) for revision in session.scalars(
        query.order_by(LyricRevision.sequence.desc()).limit(limit))]


@router.post("/{document_id}/revisions", response_model=LyricView)
def edit_lyric(document_id: str, data: LyricEdit, session: Session = Depends(session_for_request),
               request_id: Annotated[str | None, Header(alias="X-NewsRS-Request-ID", max_length=36)] = None):
    if request_id is not None:
        return _local_lyric_write(session, request_id, data, "edit", document_id)
    result, _ = _edit_lyric(document_id, data, session)
    return result


def _edit_lyric(document_id: str, data: LyricEdit, session: Session, *, agent: bool = False):
    session.execute(text("BEGIN IMMEDIATE"))
    result = _edit_lyric_locked(document_id, data, session, agent=agent)
    session.commit()
    return result


def _edit_lyric_locked(document_id: str, data: LyricEdit, session: Session, *, agent: bool = False):
    document = _document(session, document_id)
    current = _current(session, document.id)
    if current.id != data.expected_revision_id:
        raise HTTPException(status_code=409, detail="Text mezitím někdo změnil. Načtěte jej znovu.")
    changed = (data.title, data.body) != (current.title, current.body)
    if changed:
        revision = LyricRevision(document_id=document.id, sequence=current.sequence + 1,
                                 title=data.title, body=data.body, status="draft")
        session.add(revision)
        session.flush()
        if agent:
            session.add(LyricAgentRevision(revision_id=revision.id, operation='edit'))
            session.flush()
    result = _view(session, document)
    return result, changed


@router.post("/{document_id}/approval", response_model=LyricView)
def approve_lyric(document_id: str, data: ApproveInput, session: Session = Depends(session_for_request),
                  request_id: Annotated[str | None, Header(alias="X-NewsRS-Request-ID", max_length=36)] = None):
    if request_id is not None:
        return _local_lyric_write(session, request_id, data, "approve", document_id)
    session.execute(text("BEGIN IMMEDIATE"))
    result = _approve_locked(document_id, data, session)
    session.commit()
    return result


def _approve_locked(document_id: str, data: ApproveInput, session: Session):
    """Approve under the caller's write transaction, including source validation."""
    document = _document(session, document_id)
    current = _current(session, document.id)
    if current.id != data.expected_revision_id:
        raise HTTPException(status_code=409, detail="Text mezitím někdo změnil. Načtěte jej znovu.")
    if not _document_sources_confirmed(session, document):
        raise HTTPException(status_code=409, detail="Zdroj se změnil nebo již není vybraný. Vytvořte nový návrh z aktuálně potvrzené zprávy.")
    if current.status != "approved":
        session.add(LyricRevision(document_id=document.id, sequence=current.sequence + 1,
                                  title=current.title, body=current.body, status="approved"))
        session.flush()
    result = _view(session, document)
    return result
