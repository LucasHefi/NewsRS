"""Local, versioned prompts and an offline preview of trusted/untrusted input."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from newsrs.article_revisions import latest_revision
from newsrs.feeds import session_for_request
from newsrs.llm_contract import SourceContext, prepare_input
from newsrs.models import Article, ArticleDecision, Feed, PromptRevision, PromptTemplate

router = APIRouter(prefix="/api/v1/prompts", tags=["prompts"])


def clean_text(value: str) -> str:
    value = value.strip()
    if not value or any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
        raise ValueError("Text je prázdný nebo obsahuje nepovolené znaky.")
    return value


class PromptCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    instruction: str = Field(min_length=1, max_length=12000)
    _clean = field_validator("name", "instruction")(clean_text)


class PromptUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=160)
    enabled: bool | None = None
    expected_name: str | None = Field(default=None, min_length=1, max_length=160)
    expected_enabled: bool | None = None

    @field_validator("name", "expected_name")
    @classmethod
    def clean_name(cls, value):
        return clean_text(value) if value is not None else None


class RevisionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision_id: str = Field(min_length=1, max_length=36)
    instruction: str = Field(min_length=1, max_length=12000)
    _clean = field_validator("instruction")(clean_text)


class RevisionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    sequence: int
    instruction: str
    origin: Literal["local", "imported"]
    created_at: datetime


class PromptView(BaseModel):
    id: str
    name: str
    enabled: bool
    current: RevisionView


class PreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    article_id: str = Field(min_length=1, max_length=36)
    style: str = Field(default="", max_length=500)

    @field_validator("style")
    @classmethod
    def clean_style(cls, value):
        if any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError("Styl obsahuje nepovolené znaky.")
        return value.strip()


class PreviewView(BaseModel):
    prompt_revision_id: str
    article_revision_id: str
    system_instruction: str
    source_message: str


def get_template(session: Session, template_id: str) -> PromptTemplate:
    template = session.get(PromptTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Šablona nebyla nalezena.")
    return template


def current_revision(session: Session, template_id: str) -> PromptRevision:
    revision = session.scalar(select(PromptRevision).where(PromptRevision.template_id == template_id)
                              .order_by(PromptRevision.sequence.desc()).limit(1))
    if revision is None:
        raise HTTPException(status_code=409, detail="Šablona nemá žádné znění.")
    return revision


def view(session: Session, template: PromptTemplate) -> PromptView:
    return PromptView(id=template.id, name=template.name, enabled=template.enabled,
                      current=RevisionView.model_validate(current_revision(session, template.id)))


@router.get("", response_model=list[PromptView])
def list_prompts(response: Response, q: str = Query(default='', max_length=160),
                 offset: int = Query(default=0, ge=0, le=100000),
                 limit: int = Query(default=200, ge=1, le=201), enabled: bool | None = None,
                 session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    query = select(PromptTemplate)
    if q.strip():
        query = query.where(func.newsrs_casefold(PromptTemplate.name).contains(q.strip().casefold(), autoescape=True))
    if enabled is not None:
        query = query.where(PromptTemplate.enabled.is_(enabled))
    templates = list(session.scalars(query.order_by(PromptTemplate.name, PromptTemplate.id).offset(offset).limit(limit)))
    return [view(session, template) for template in templates]


@router.post("", response_model=PromptView, status_code=201)
def create_prompt(data: PromptCreate, session: Session = Depends(session_for_request)):
    template = PromptTemplate(name=data.name, enabled=True)
    session.add(template)
    session.flush()
    session.add(PromptRevision(template_id=template.id, sequence=1, instruction=data.instruction))
    session.commit()
    return view(session, template)


@router.patch("/{template_id}", response_model=PromptView)
def update_prompt(template_id: str, data: PromptUpdate, session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN IMMEDIATE"))
    template = get_template(session, template_id)
    if ((data.expected_name is not None and template.name != data.expected_name)
            or (data.expected_enabled is not None and template.enabled != data.expected_enabled)):
        raise HTTPException(status_code=409, detail="Prompt se mezitím změnil. Obnovte seznam a změnu zkontrolujte.")
    if data.name is not None:
        template.name = data.name
    if data.enabled is not None:
        template.enabled = data.enabled
    session.commit()
    return view(session, template)


@router.get("/{template_id}/revisions", response_model=list[RevisionView])
def prompt_history(template_id: str, response: Response,
                   limit: int | None = Query(default=None, ge=1, le=201),
                   offset: int = Query(default=0, ge=0, le=1000000),
                   session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    get_template(session, template_id)
    return list(session.scalars(select(PromptRevision).where(PromptRevision.template_id == template_id)
                                .order_by(PromptRevision.sequence.desc()).offset(offset).limit(limit)))


@router.post("/{template_id}/revisions", response_model=PromptView)
def revise_prompt(template_id: str, data: RevisionCreate, session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN IMMEDIATE"))
    template = get_template(session, template_id)
    current = current_revision(session, template.id)
    if current.id != data.expected_revision_id:
        raise HTTPException(status_code=409, detail="Šablonu mezitím někdo změnil. Načtěte ji znovu.")
    if data.instruction != current.instruction:
        session.add(PromptRevision(template_id=template.id, sequence=current.sequence + 1, instruction=data.instruction))
        session.flush()
    session.commit()
    return view(session, template)


@router.post("/{template_id}/preview", response_model=PreviewView)
def preview_prompt(template_id: str, data: PreviewInput, session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN"))
    template = get_template(session, template_id)
    if not template.enabled:
        raise HTTPException(status_code=409, detail="Pozastavenou šablonu nelze použít.")
    prompt_revision = current_revision(session, template.id)
    article = session.get(Article, data.article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="Zpráva nebyla nalezena.")
    article_revision = latest_revision(session, article.id)
    decision = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article.id)
                              .order_by(ArticleDecision.sequence.desc()).limit(1))
    if article_revision is None or decision is None or decision.decision != "selected" or decision.revision_id != article_revision.id:
        raise HTTPException(status_code=409, detail="Nejprve vyberte a potvrďte aktuální znění zprávy.")
    feed = session.get(Feed, article.feed_id)
    prepared = prepare_input(prompt_revision.instruction, SourceContext(
        article_revision_id=article_revision.id, source_title=feed.title, source_url=feed.url,
        article_title=article_revision.title, article_summary=article_revision.summary, article_url=article_revision.url,
    ), style=data.style)
    return PreviewView(prompt_revision_id=prompt_revision.id, article_revision_id=article_revision.id,
                       system_instruction=prepared.system_instruction, source_message=prepared.source_message)
