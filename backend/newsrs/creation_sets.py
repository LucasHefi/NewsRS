"""Versioned creation-set library and explicit, side-effect-free preparation."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import CreationSet, CreationSetRevision, MusicStyle, MusicStyleRevision, PromptRevision, PromptTemplate, utc_now
from newsrs.music_styles import CatalogDelete, canonical_id
from newsrs.music_duration import FULL_TEXT_DURATION, duration_supported
from newsrs.prompts import clean_text, current_revision

router = APIRouter(prefix='/api/v1/creation-sets', tags=['creation-sets'])


class SetContent(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default='', max_length=1000)
    enabled: bool = True
    prompt_revision_id: str = Field(min_length=36, max_length=36)
    style_revision_id: str = Field(min_length=36, max_length=36)
    lyric_style: str = Field(default='', max_length=500)
    output_limit: int = Field(default=1024, ge=16, le=8192)
    timeout_seconds: int = Field(default=60, ge=1, le=120)
    model: Literal['yue2-3b-q8_0','yue2-3b-q5_k_m','yue2-3b-q6_k','acestep-v15-turbo'] = 'yue2-3b-q8_0'
    duration_seconds: int = Field(default=45, ge=5, le=FULL_TEXT_DURATION)
    steps: int = Field(default=32, ge=1, le=64)
    seed: int = Field(default=42, ge=0, le=2**31-1)
    prevent_early_end: bool = False

    _name = field_validator('name')(clean_text)
    _ids = field_validator('prompt_revision_id', 'style_revision_id')(canonical_id)

    @field_validator('description', 'lyric_style')
    @classmethod
    def clean_optional(cls, value):
        if any(ord(c) == 0 or 0xD800 <= ord(c) <= 0xDFFF for c in value): raise ValueError('Nepovolený text.')
        return value.strip()

    @model_validator(mode='after')
    def compatible(self):
        if not duration_supported(self.model, self.duration_seconds, self.prevent_early_end):
            raise ValueError('Tuto délku nebo režim ukončení zvolený model nepodporuje.')
        return self


class SetCreate(SetContent):
    id: str = Field(min_length=36, max_length=36)
    _id = field_validator('id')(canonical_id)


class SetUpdate(SetContent):
    expected_revision_id: str = Field(min_length=36, max_length=36)
    _id = field_validator('expected_revision_id')(canonical_id)


class SetDuplicate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(min_length=36, max_length=36)
    expected_revision_id: str = Field(min_length=36, max_length=36)
    name: str = Field(min_length=1, max_length=160)
    _ids = field_validator('id', 'expected_revision_id')(canonical_id)
    _name = field_validator('name')(clean_text)


class SetView(SetContent):
    model_config = ConfigDict(from_attributes=True)
    id: str
    set_id: str
    sequence: int
    created_at: datetime


class SetPrepare(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_revision_id: str = Field(min_length=36, max_length=36)
    _id = field_validator('expected_revision_id')(canonical_id)


class PreparedPrompt(BaseModel):
    id: str
    name: str
    revision_id: str
    sequence: int
    instruction: str


class PreparedStyle(BaseModel):
    id: str
    name: str
    revision_id: str
    sequence: int
    instruction: str
    description: str
    created_at: datetime
    enabled: bool


class PreparedSet(BaseModel):
    set: SetView
    prompt: PreparedPrompt
    style: PreparedStyle


def _id_or_422(value):
    try: return canonical_id(value)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None


def _current(session: Session, set_id: str, *, include_deleted: bool = False):
    query = select(CreationSetRevision).join(CreationSet).where(CreationSetRevision.set_id == set_id)
    if not include_deleted:
        query = query.where(CreationSet.deleted_at.is_(None))
    row = session.scalar(query.order_by(CreationSetRevision.sequence.desc()).limit(1))
    if row is None: raise HTTPException(404, 'Sada nebyla nalezena.')
    return row


def resolve(session: Session, content: SetContent):
    prompt = session.get(PromptRevision, content.prompt_revision_id)
    style = session.get(MusicStyleRevision, content.style_revision_id)
    if prompt is None or style is None: raise HTTPException(409, 'Verze promptu nebo hudebního stylu nebyla nalezena.')
    if session.get(MusicStyle, style.style_id).deleted_at is not None:
        raise HTTPException(409, 'Hudební styl byl smazán. Vyberte jiný styl.')
    template = session.get(PromptTemplate, prompt.template_id)
    current_style = session.scalar(select(MusicStyleRevision).where(MusicStyleRevision.style_id == style.style_id)
                                   .order_by(MusicStyleRevision.sequence.desc()).limit(1))
    if template is None: raise HTTPException(409, 'Prompt není dostupný.')
    current_prompt = current_revision(session, template.id)
    return prompt, template, style, bool(template.enabled and current_prompt.id == prompt.id), bool(current_style and current_style.id == style.id and style.enabled)


def _new(session, identifier, content):
    if session.get(CreationSet, identifier): raise HTTPException(409, 'Identifikátor již existuje; ověřte uloženou sadu.')
    resolve(session, content)
    session.add(CreationSet(id=identifier)); session.flush()
    row = CreationSetRevision(set_id=identifier, sequence=1, **content.model_dump())
    session.add(row); session.flush(); return row


def require_current_revision(session: Session, revision_id: str) -> CreationSetRevision:
    row = session.get(CreationSetRevision, revision_id)
    if (row is None or not row.enabled or session.get(CreationSet, row.set_id).deleted_at is not None
            or _current(session, row.set_id).id != row.id):
        raise HTTPException(409, 'Sada se změnila, je pozastavená nebo byla smazána. Vyberte dostupnou předvolbu.')
    content = SetContent.model_validate({key:getattr(row, key) for key in SetContent.model_fields})
    _, _, _, prompt_current, style_current = resolve(session, content)
    if not prompt_current or not style_current:
        raise HTTPException(409, 'Prompt nebo hudební styl sady se změnil či je pozastavený. Upravte sadu.')
    return row


@router.get('', response_model=list[SetView])
def list_sets(response: Response, limit: int = Query(default=100, ge=1, le=200),
              offset: int = Query(default=0, ge=0, le=100000), q: str = Query(default='', max_length=160),
              enabled: bool | None = None, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    latest = select(CreationSetRevision.set_id, func.max(CreationSetRevision.sequence).label('seq')).group_by(CreationSetRevision.set_id).subquery()
    query = (select(CreationSetRevision).join(latest, (CreationSetRevision.set_id == latest.c.set_id) &
        (CreationSetRevision.sequence == latest.c.seq)).join(CreationSet).where(CreationSet.deleted_at.is_(None)))
    if q.strip(): query = query.where(func.newsrs_casefold(CreationSetRevision.name).contains(q.strip().casefold(), autoescape=True))
    if enabled is not None: query = query.where(CreationSetRevision.enabled.is_(enabled))
    return list(session.scalars(query.order_by(CreationSetRevision.name, CreationSetRevision.set_id).offset(offset).limit(limit)))


@router.post('', response_model=SetView, status_code=201)
def create_set(data: SetCreate, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    row = _new(session, data.id, SetContent.model_validate(data.model_dump(exclude={'id'})))
    result = SetView.model_validate(row); session.commit(); return result


@router.get('/revisions/{revision_id}', response_model=SetView)
def get_revision(revision_id: str, response: Response, session: Session = Depends(session_for_request)):
    row = session.get(CreationSetRevision, _id_or_422(revision_id))
    if row is None: raise HTTPException(404, 'Verze sady nebyla nalezena.')
    response.headers['Cache-Control'] = 'private, no-store'; return row


@router.get('/{set_id}', response_model=SetView)
def get_set(set_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'; return _current(session, _id_or_422(set_id))


@router.get('/{set_id}/revisions', response_model=list[SetView])
def list_revisions(set_id: str, response: Response, limit: int = Query(default=100, ge=1, le=200),
                   offset: int = Query(default=0, ge=0, le=100000), session: Session = Depends(session_for_request)):
    identifier = _id_or_422(set_id); _current(session, identifier)
    response.headers['Cache-Control'] = 'private, no-store'
    return list(session.scalars(select(CreationSetRevision).where(CreationSetRevision.set_id == identifier)
                                .order_by(CreationSetRevision.sequence.desc()).offset(offset).limit(limit)))


@router.put('/{set_id}', response_model=SetView)
def update_set(set_id: str, data: SetUpdate, session: Session = Depends(session_for_request)):
    identifier = _id_or_422(set_id); session.execute(text('BEGIN IMMEDIATE')); current = _current(session, identifier)
    if current.id != data.expected_revision_id: raise HTTPException(409, 'Sada se mezitím změnila. Načtěte ji znovu.')
    content = SetContent.model_validate(data.model_dump(exclude={'expected_revision_id'})); resolve(session, content)
    if any(getattr(current, key) != value for key, value in content.model_dump().items()):
        current = CreationSetRevision(set_id=identifier, sequence=current.sequence + 1, **content.model_dump())
        session.add(current); session.flush()
    result = SetView.model_validate(current); session.commit(); return result


@router.delete('/{set_id}', status_code=204)
def delete_set(set_id: str, data: CatalogDelete, session: Session = Depends(session_for_request)):
    identifier = _id_or_422(set_id)
    session.execute(text('BEGIN IMMEDIATE'))
    current = _current(session, identifier, include_deleted=True)
    if current.id != data.expected_revision_id:
        raise HTTPException(409, 'Sada se mezitím změnila. Načtěte ji znovu.')
    preset = session.get(CreationSet, identifier)
    if preset.deleted_at is None:
        pending = session.execute(text('''SELECT 1 FROM song_wizard_runs AS run
            JOIN creation_set_revisions AS used ON used.id = json_extract(run.settings, '$.creation_set_revision_id')
            WHERE used.set_id = :id AND run.stage != 'queued' AND run.error IS NULL LIMIT 1'''), {'id': identifier}).first()
        if pending:
            raise HTTPException(409, 'Předvolbu používá rozpracovaná skladba v průvodci.')
        preset.deleted_at = utc_now()
    session.commit()
    return Response(status_code=204)


def update_set_with_revision_id(set_id: str, data, session: Session) -> SetView:
    """Create or replay an immutable agent-selected revision under one lock."""
    session.execute(text('BEGIN IMMEDIATE'))
    content = SetContent.model_validate(data.model_dump(exclude={'expected_revision_id', 'request_revision_id'}))
    existing = session.get(CreationSetRevision, data.request_revision_id)
    if existing is not None:
        predecessor = session.scalar(select(CreationSetRevision).where(
            CreationSetRevision.set_id == set_id, CreationSetRevision.sequence == existing.sequence - 1))
        if (existing.set_id != set_id or predecessor is None or predecessor.id != data.expected_revision_id
                or any(getattr(existing, key) != value for key, value in content.model_dump().items())):
            raise HTTPException(409, 'Identifikátor verze již patří jinému zadání.')
        result = SetView.model_validate(existing); session.commit(); return result
    current = _current(session, set_id)
    if current.id != data.expected_revision_id:
        raise HTTPException(409, 'Sada se mezitím změnila. Načtěte ji znovu.')
    resolve(session, content)
    row = CreationSetRevision(id=data.request_revision_id, set_id=set_id, sequence=current.sequence + 1,
                              **content.model_dump())
    session.add(row); session.flush()
    result = SetView.model_validate(row); session.commit(); return result


@router.post('/{set_id}/duplicate', response_model=SetView, status_code=201)
def duplicate_set(set_id: str, data: SetDuplicate, session: Session = Depends(session_for_request)):
    identifier = _id_or_422(set_id); session.execute(text('BEGIN IMMEDIATE')); current = _current(session, identifier)
    if current.id != data.expected_revision_id: raise HTTPException(409, 'Sada se mezitím změnila. Načtěte ji znovu.')
    content = SetContent.model_validate({**{key:getattr(current, key) for key in SetContent.model_fields}, 'name':data.name, 'enabled':True})
    row = _new(session, data.id, content); result = SetView.model_validate(row); session.commit(); return result


@router.post('/{set_id}/prepare')
def prepare_set(set_id: str, data: SetPrepare, response: Response, session: Session = Depends(session_for_request)):
    identifier = _id_or_422(set_id); session.execute(text('BEGIN'))
    row = require_current_revision(session, data.expected_revision_id)
    if row.set_id != identifier: raise HTTPException(409, 'Verze nepatří vybrané sadě.')
    content = SetContent.model_validate({key:getattr(row, key) for key in SetContent.model_fields})
    prompt, template, style, prompt_current, style_current = resolve(session, content)
    if not prompt_current or not style_current: raise HTTPException(409, 'Prompt nebo hudební styl sady se změnil či je pozastavený. Upravte sadu.')
    response.headers['Cache-Control'] = 'private, no-store'
    return {'set':SetView.model_validate(row), 'prompt':{'id':template.id, 'name':template.name, 'revision_id':prompt.id,
            'sequence':prompt.sequence, 'instruction':prompt.instruction}, 'style':{'id':style.style_id, 'name':style.name,
            'revision_id':style.id, 'sequence':style.sequence, 'instruction':style.instruction,
            'description':style.description, 'created_at':style.created_at, 'enabled':style.enabled}}
