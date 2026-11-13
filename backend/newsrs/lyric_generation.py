"""Explicit text generation with idempotency and source provenance."""
import asyncio
from datetime import datetime, timedelta
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.credential_store import CredentialError, CredentialStore
from newsrs.llm_contract import (ProviderError, ProviderRequest, SourceContext, execute_provider, prepare_input)
from newsrs.llm_providers import AnthropicProvider, LocalOpenAICompatibleProvider, OpenAIProvider, _local_endpoint
from newsrs.lyrics import GenerationInputView, _source_is_confirmed, _selected_additional_sources
from newsrs.models import (Article, ArticleDecision, ArticleRevision, Feed, LyricDocument, LyricGeneration, PluginGeneration,
                           LyricDocumentSource, LyricGenerationSource,
                           LyricRevision, PromptRevision, PromptTemplate, utc_now)
from newsrs.prompts import clean_text, current_revision
from newsrs.source_selection import AdditionalSource, ensure_distinct_sources
from newsrs.plugin_host import configured_plugin, configured_plugins, runtime_available

router = APIRouter(prefix="/api/v1/lyric-generations", tags=["lyric-generations"])


class GenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_key: str = Field(min_length=36, max_length=36)
    article_id: str = Field(min_length=36, max_length=36)
    article_revision_id: str = Field(min_length=36, max_length=36)
    additional_sources: list[AdditionalSource] = Field(default_factory=list, max_length=9)
    prompt_id: str = Field(min_length=36, max_length=36)
    prompt_revision_id: str = Field(min_length=36, max_length=36)
    creation_set_revision_id: str | None = Field(default=None, min_length=36, max_length=36)
    title: str = Field(min_length=1, max_length=200)
    model: str = Field(min_length=1, max_length=200)
    style: str = Field(default="", max_length=500)
    output_limit: int = Field(default=1024, ge=1, le=8192)
    timeout_seconds: int = Field(default=60, ge=1, le=120)
    _clean = field_validator("title", "model")(clean_text)

    @model_validator(mode="after")
    def unique_sources(self):
        ensure_distinct_sources(self.article_id, self.article_revision_id, self.additional_sources)
        return self

    @field_validator("request_key", "article_id", "article_revision_id", "prompt_id", "prompt_revision_id")
    @classmethod
    def canonical_key(cls, value):
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except (ValueError, AttributeError):
            raise ValueError("Neplatný identifikátor požadavku.") from None
        return value

    @field_validator('creation_set_revision_id')
    @classmethod
    def valid_creation_set(cls, value):
        return cls.canonical_key(value) if value is not None else None

    @field_validator("style")
    @classmethod
    def valid_style(cls, value):
        if any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError("Neplatný styl.")
        return value.strip()


class LocalGenerationInput(GenerationInput):
    endpoint: str = Field(min_length=1, max_length=128)


class CloudGenerationInput(GenerationInput):
    provider: Literal["openai", "anthropic"]
    confirm_external: bool
    output_limit: int = Field(default=1024, ge=16, le=8192)

    @field_validator("confirm_external")
    @classmethod
    def confirm_sending(cls, value):
        if value is not True:
            raise ValueError("Předání poskytovateli musí být potvrzeno.")
        return value


class PluginGenerationInput(GenerationInput):
    plugin_id: str = Field(min_length=2, max_length=63, pattern=r'^[a-z][a-z0-9-]*$')
    plugin_version: str = Field(min_length=5, max_length=64, pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$')
    manifest_sha256: str = Field(min_length=64, max_length=64, pattern=r'^[a-f0-9]{64}$')
    confirm_plugin: bool

    @field_validator('confirm_plugin')
    @classmethod
    def confirm_plugin_access(cls, value):
        if value is not True:
            raise ValueError('Předání podkladů pluginu musí být potvrzeno.')
        return value


def make_provider(endpoint: str):
    return LocalOpenAICompatibleProvider(endpoint)


def _hash(data: GenerationInput) -> str:
    values = data.model_dump(exclude={"request_key"})
    if not values["additional_sources"]:
        values.pop("additional_sources")  # Preserve idempotency for existing one-source requests.
    if values['creation_set_revision_id'] is None:
        values.pop('creation_set_revision_id')
    serialized = json.dumps(values, ensure_ascii=False,
                            sort_keys=True, separators=(",", ":"))
    return sha256(serialized.encode("utf-8")).hexdigest()


class GenerationStatus(BaseModel):
    id: str
    status: Literal["running", "uncertain", "completed", "failed", "interrupted"]
    model_requested: str
    model_returned: str | None
    document_id: str | None
    failure_code: str | None
    input_tokens: int | None
    output_tokens: int | None
    created_at: datetime
    updated_at: datetime


class GenerationHistoryItem(GenerationStatus):
    provider: Literal['local', 'openai', 'anthropic', 'plugin']
    prompt_name: str
    article_title: str


class GenerationRequestInputView(GenerationInputView):
    generation_id: str
    creation_set_revision_id: str | None


def _status(generation: LyricGeneration) -> GenerationStatus:
    status = generation.status
    if status == "running" and utc_now() > generation.created_at + timedelta(seconds=generation.timeout_seconds + 10):
        status = "uncertain"
    return GenerationStatus(id=generation.id, status=status, model_requested=generation.model_requested,
        model_returned=generation.model_returned, document_id=generation.document_id,
        failure_code=generation.failure_code, input_tokens=generation.input_tokens,
        output_tokens=generation.output_tokens, created_at=generation.created_at, updated_at=generation.updated_at)


def _fail(session: Session, generation_id: str, code: str) -> GenerationStatus:
    session.execute(text("BEGIN IMMEDIATE"))
    generation = session.get(LyricGeneration, generation_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="Generování nebylo nalezeno.")
    if generation.status == "running":
        generation.status = "failed"; generation.failure_code = code; generation.updated_at = utc_now()
    result = _status(generation); session.commit(); return result


@router.get('/plugin-status')
def plugin_status(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        configured = configured_plugin()
        if configured is None:
            items = configured_plugins()
            if len(items) > 1:
                return {'configured': False, 'reason': 'multiple_plugins'}
            if not items:
                return {'configured': False, 'reason': 'not_configured'}
            configured = items[0]
        manifest, digest, _ = configured
        return {'configured': True, 'plugin_id': manifest.plugin_id, 'version': manifest.version,
                'manifest_sha256': digest, 'entrypoint_sha256': manifest.entrypoint_sha256,
                'permissions': manifest.permissions, 'runtime_verified': False}
    except (OSError, ValueError, AttributeError, TypeError):
        return {'configured': False, 'reason': 'invalid_configuration'}


@router.get('/plugins')
def list_plugins(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        items = configured_plugins()
        return {'plugins': [{'plugin_id': m.plugin_id, 'version': m.version, 'manifest_sha256': digest,
                             'entrypoint_sha256': m.entrypoint_sha256, 'permissions': m.permissions,
                             'runtime_verified': False} for m, digest, _ in items],
                'reason': None if items else 'not_configured',
                'runtime': 'unchecked' if runtime_available() else 'unavailable'}
    except (OSError, ValueError, AttributeError, TypeError):
        return {'plugins': [], 'reason': 'invalid_configuration',
                'runtime': 'unchecked' if runtime_available() else 'unavailable'}


@router.get("/by-request/{request_key}", response_model=GenerationStatus)
def get_generation_by_request(request_key: str, session: Session = Depends(session_for_request)):
    generation = session.scalar(select(LyricGeneration).where(LyricGeneration.request_key == request_key))
    if generation is None:
        raise HTTPException(status_code=404, detail="Požadavek nebyl nalezen.")
    return _status(generation)


@router.get('', response_model=list[GenerationHistoryItem])
def generation_history(response: Response, limit: int = Query(default=25, ge=1, le=100),
                       offset: int = Query(default=0, ge=0, le=1000000),
                       session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    session.execute(text('BEGIN'))
    rows = session.execute(select(LyricGeneration, ArticleRevision, PluginGeneration)
        .join(ArticleRevision, ArticleRevision.id == LyricGeneration.article_revision_id)
        .outerjoin(PluginGeneration, PluginGeneration.generation_id == LyricGeneration.id)
        .order_by(LyricGeneration.created_at.desc(), LyricGeneration.id).offset(offset).limit(limit))
    return [GenerationHistoryItem(**_status(generation).model_dump(),
            provider='plugin' if plugin else generation.provider, prompt_name=generation.prompt_name,
            article_title=source.title) for generation, source, plugin in rows]


@router.get('/{generation_id}/input', response_model=GenerationRequestInputView)
def generation_input(generation_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    generation = session.get(LyricGeneration, generation_id)
    if generation is None:
        raise HTTPException(404, 'Generování nebylo nalezeno.', headers={'Cache-Control': 'private, no-store'})
    return GenerationRequestInputView(generation_id=generation.id, prompt_revision_id=generation.prompt_revision_id,
        creation_set_revision_id=generation.creation_set_revision_id,
        system_instruction=generation.system_instruction, source_message=generation.source_message,
        output_limit=generation.output_limit, timeout_seconds=generation.timeout_seconds)


@router.get("/{generation_id}", response_model=GenerationStatus)
def get_generation(generation_id: str, session: Session = Depends(session_for_request)):
    generation = session.get(LyricGeneration, generation_id)
    if generation is None:
        raise HTTPException(status_code=404, detail="Generování nebylo nalezeno.")
    return _status(generation)


@router.post("", response_model=GenerationStatus)
async def generate_local(data: LocalGenerationInput, session: Session = Depends(session_for_request)):
    try:
        _local_endpoint(data.endpoint)
    except ProviderError:
        raise HTTPException(status_code=422, detail="Zadejte místní adresu 127.0.0.1 nebo [::1] bez přihlašovacích údajů.") from None
    return await _generate(data, session, "local", data.endpoint)


@router.post("/cloud", response_model=GenerationStatus)
async def generate_cloud(data: CloudGenerationInput, session: Session = Depends(session_for_request)):
    endpoint = {"openai": "https://api.openai.com/v1/responses",
                "anthropic": "https://api.anthropic.com/v1/messages"}[data.provider]
    return await _generate(data, session, data.provider, endpoint)


@router.post('/plugin', response_model=GenerationStatus)
async def generate_plugin(data: PluginGenerationInput, session: Session = Depends(session_for_request)):
    return await _generate(data, session, 'plugin', '')


async def _generate(data: GenerationInput, session: Session, provider_name: str, endpoint: str):
    fingerprint = _hash(data)
    session.execute(text("BEGIN IMMEDIATE"))
    existing = session.scalar(select(LyricGeneration).where(LyricGeneration.request_key == data.request_key))
    if existing:
        if existing.request_hash != fingerprint:
            raise HTTPException(status_code=409, detail="Identifikátor již patří jinému požadavku.")
        return _status(existing)
    if data.creation_set_revision_id is not None:
        from newsrs.creation_sets import require_current_revision
        require_current_revision(session, data.creation_set_revision_id)
    plugin_config = None
    if provider_name == 'plugin':
        try:
            plugin_config = next((item for item in configured_plugins() if item[0].plugin_id == data.plugin_id), None)
        except (OSError, ValueError, AttributeError, TypeError):
            plugin_config = None
        if plugin_config is None:
            raise HTTPException(status_code=409, detail='Plugin není nastavený nebo jeho soubory neprošly kontrolou.')
        manifest, digest, _ = plugin_config
        if not isinstance(data, PluginGenerationInput) or (manifest.plugin_id, manifest.version, digest) != (data.plugin_id, data.plugin_version, data.manifest_sha256):
            raise HTTPException(status_code=409, detail='Plugin se změnil. Zkontrolujte jej a potvrďte znovu.')
        if not runtime_available():
            raise HTTPException(status_code=409, detail='V tomto prostředí nejsou dostupné součásti pro izolované spuštění pluginu.')
        endpoint = 'plugin://' + manifest.plugin_id
    article = session.get(Article, data.article_id)
    source = session.get(ArticleRevision, data.article_revision_id)
    template = session.get(PromptTemplate, data.prompt_id)
    if article is None or source is None or source.article_id != article.id or not _source_is_confirmed(session, source):
        raise HTTPException(status_code=409, detail="Zpráva se změnila nebo již není vybraná. Obnovte seznam.")
    if template is None or not template.enabled:
        raise HTTPException(status_code=409, detail="Prompt není dostupný nebo je pozastavený.")
    prompt = current_revision(session, template.id)
    if prompt.id != data.prompt_revision_id:
        raise HTTPException(status_code=409, detail="Prompt se změnil. Načtěte jej znovu.")
    decision = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article.id)
                              .order_by(ArticleDecision.sequence.desc()).limit(1))
    feed = session.get(Feed, article.feed_id)
    extras = _selected_additional_sources(session, data.additional_sources)
    prepared = prepare_input(prompt.instruction, SourceContext(source.id, feed.title, feed.url,
        source.title, source.summary, source.url), data.style, tuple(SourceContext(extra.id, title, url,
            extra.title, extra.summary, extra.url) for extra, _, title, url in extras))
    generation = LyricGeneration(request_key=data.request_key, request_hash=fingerprint,
        article_revision_id=source.id, selection_decision_id=decision.id, prompt_revision_id=prompt.id,
        creation_set_revision_id=data.creation_set_revision_id,
        prompt_name=template.name, status="running", provider='local' if provider_name == 'plugin' else provider_name, model_requested=data.model, endpoint=endpoint,
        system_instruction=prepared.system_instruction, source_message=prepared.source_message,
        output_limit=data.output_limit, timeout_seconds=data.timeout_seconds)
    session.add(generation); session.flush()
    if plugin_config is not None:
        manifest, digest, _ = plugin_config
        session.add(PluginGeneration(generation_id=generation.id, plugin_id=manifest.plugin_id,
            plugin_version=manifest.version, manifest_sha256=digest, entrypoint_sha256=manifest.entrypoint_sha256))
    for position, (extra, extra_decision, title, url) in enumerate(extras, 1):
        session.add(LyricGenerationSource(generation_id=generation.id, position=position,
            article_revision_id=extra.id, selection_decision_id=extra_decision.id, source_title=title, source_url=url))
    generation_id = generation.id
    source_title, source_url = feed.title, feed.url
    session.commit()

    request = ProviderRequest(model=data.model, input=prepared, max_output_tokens=data.output_limit,
                              timeout_seconds=data.timeout_seconds)
    try:
        if provider_name == "local":
            provider = make_provider(endpoint)
        elif provider_name == 'plugin':
            provider = plugin_config[2]
        else:
            try:
                key = await asyncio.to_thread(lambda: CredentialStore.system().get(provider_name))
            except CredentialError:
                return _fail(session, generation_id, "credential_unavailable")
            if not key:
                return _fail(session, generation_id, "credential_missing")
            provider = OpenAIProvider(key) if provider_name == "openai" else AnthropicProvider(key)
        result = await execute_provider(provider, request)
    except ProviderError as exc:
        return _fail(session, generation_id, exc.category.value)
    except asyncio.CancelledError:
        session.execute(text("BEGIN IMMEDIATE"))
        interrupted = session.get(LyricGeneration, generation_id)
        if interrupted and interrupted.status == "running":
            interrupted.status = "interrupted"; interrupted.updated_at = utc_now()
        session.commit()
        raise

    if len(result.text) > 20000:
        return _fail(session, generation_id, "invalid_output")

    session.execute(text("BEGIN IMMEDIATE"))
    generation = session.get(LyricGeneration, generation_id)
    source = session.get(ArticleRevision, generation.article_revision_id)
    extras = list(session.scalars(select(LyricGenerationSource).where(LyricGenerationSource.generation_id == generation.id)
                                  .order_by(LyricGenerationSource.position)))
    if not _source_is_confirmed(session, source, generation.selection_decision_id) or any(not _source_is_confirmed(session, session.get(ArticleRevision, item.article_revision_id), item.selection_decision_id) for item in extras):
        generation.status = "failed"; generation.failure_code = "source_changed"; generation.updated_at = utc_now()
        status = _status(generation); session.commit(); return status
    # The database's historical `local_ai` value means AI-generated for legacy
    # rows; the API derives the precise cloud/local origin from provider.
    document = LyricDocument(article_revision_id=generation.article_revision_id,
        selection_decision_id=generation.selection_decision_id, source_title=source_title,
        source_url=source_url, origin="local_ai")
    session.add(document); session.flush()
    for item in extras:
        session.add(LyricDocumentSource(document_id=document.id, position=item.position,
            article_revision_id=item.article_revision_id, selection_decision_id=item.selection_decision_id,
            source_title=item.source_title, source_url=item.source_url))
    session.add(LyricRevision(document_id=document.id, sequence=1, title=data.title, body=result.text, status="draft"))
    generation.status = "completed"; generation.document_id = document.id; generation.model_returned = result.model
    generation.input_tokens = result.input_tokens; generation.output_tokens = result.output_tokens; generation.updated_at = utc_now()
    status = _status(generation); session.commit(); return status
