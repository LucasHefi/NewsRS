"""Local versioned music styles; each revision is an immutable complete snapshot."""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import MusicStyle, MusicStyleRevision, utc_now
from newsrs.prompts import clean_text

router = APIRouter(prefix='/api/v1/music/styles', tags=['music-styles'])


def canonical_id(value: str) -> str:
    try:
        if str(UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Neplatný identifikátor.') from None
    return value


class StyleContent(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default='', max_length=1000)
    instruction: str = Field(min_length=1, max_length=500)
    enabled: bool = True

    _required = field_validator('name', 'instruction')(clean_text)

    @field_validator('description')
    @classmethod
    def clean_description(cls, value):
        if any(ord(ch) == 0 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError('Popis obsahuje nepovolené znaky.')
        return value.strip()


class StyleCreate(StyleContent):
    id: str = Field(min_length=36, max_length=36)
    _id = field_validator('id')(canonical_id)


class StyleUpdate(StyleContent):
    expected_revision_id: str = Field(min_length=36, max_length=36)
    _id = field_validator('expected_revision_id')(canonical_id)


class StyleDuplicate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(min_length=36, max_length=36)
    expected_revision_id: str = Field(min_length=36, max_length=36)
    name: str = Field(min_length=1, max_length=160)
    _ids = field_validator('id', 'expected_revision_id')(canonical_id)
    _name = field_validator('name')(clean_text)


class CatalogDelete(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_revision_id: str = Field(min_length=36, max_length=36)
    _id = field_validator('expected_revision_id')(canonical_id)


class StyleRevisionView(StyleContent):
    model_config = ConfigDict(from_attributes=True)
    id: str
    style_id: str
    sequence: int
    created_at: datetime


def _current(session: Session, style_id: str, *, include_deleted: bool = False) -> MusicStyleRevision:
    query = select(MusicStyleRevision).join(MusicStyle).where(MusicStyleRevision.style_id == style_id)
    if not include_deleted:
        query = query.where(MusicStyle.deleted_at.is_(None))
    current = session.scalar(query.order_by(MusicStyleRevision.sequence.desc()).limit(1))
    if current is None:
        raise HTTPException(404, 'Hudební styl nebyl nalezen.')
    return current


def _new(session: Session, identifier: str, content: StyleContent) -> MusicStyleRevision:
    if session.get(MusicStyle, identifier):
        raise HTTPException(409, 'Identifikátor již existuje; před dalším pokusem ověřte uložený styl.')
    session.add(MusicStyle(id=identifier)); session.flush()
    revision = MusicStyleRevision(style_id=identifier, sequence=1, **content.model_dump())
    session.add(revision); session.flush()
    return revision


@router.get('', response_model=list[StyleRevisionView])
def list_styles(response: Response, limit: int = Query(default=100, ge=1, le=200),
                offset: int = Query(default=0, ge=0, le=100000), q: str = Query(default='', max_length=160),
                enabled: bool | None = None, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    latest = select(MusicStyleRevision.style_id, func.max(MusicStyleRevision.sequence).label('seq')).group_by(MusicStyleRevision.style_id).subquery()
    query = (select(MusicStyleRevision).join(latest, (MusicStyleRevision.style_id == latest.c.style_id) &
        (MusicStyleRevision.sequence == latest.c.seq)).join(MusicStyle).where(MusicStyle.deleted_at.is_(None)))
    if q.strip(): query = query.where(func.newsrs_casefold(MusicStyleRevision.name).contains(q.strip().casefold(), autoescape=True))
    if enabled is not None: query = query.where(MusicStyleRevision.enabled.is_(enabled))
    return list(session.scalars(query.order_by(MusicStyleRevision.name, MusicStyleRevision.style_id).offset(offset).limit(limit)))


@router.post('', response_model=StyleRevisionView, status_code=201)
def create_style(data: StyleCreate, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    revision = _new(session, data.id, StyleContent.model_validate(data.model_dump(exclude={'id'})))
    result = StyleRevisionView.model_validate(revision); session.commit(); return result


@router.get('/revisions/{revision_id}', response_model=StyleRevisionView)
def get_revision(revision_id: str, response: Response, session: Session = Depends(session_for_request)):
    try: canonical_id(revision_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    revision = session.get(MusicStyleRevision, revision_id)
    if revision is None:
        raise HTTPException(404, 'Verze hudebního stylu nebyla nalezena.')
    response.headers['Cache-Control'] = 'private, no-store'
    return revision


@router.get('/{style_id}', response_model=StyleRevisionView)
def get_style(style_id: str, response: Response, session: Session = Depends(session_for_request)):
    try: canonical_id(style_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    response.headers['Cache-Control'] = 'private, no-store'
    return _current(session, style_id)


@router.get('/{style_id}/revisions', response_model=list[StyleRevisionView])
def list_revisions(style_id: str, response: Response, limit: int = Query(default=100, ge=1, le=200),
                   offset: int = Query(default=0, ge=0, le=100000), session: Session = Depends(session_for_request)):
    try: canonical_id(style_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    _current(session, style_id)
    response.headers['Cache-Control'] = 'private, no-store'
    return list(session.scalars(select(MusicStyleRevision).where(MusicStyleRevision.style_id == style_id)
                                .order_by(MusicStyleRevision.sequence.desc()).offset(offset).limit(limit)))


@router.put('/{style_id}', response_model=StyleRevisionView)
def update_style(style_id: str, data: StyleUpdate, session: Session = Depends(session_for_request)):
    try: canonical_id(style_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'))
    current = _current(session, style_id)
    if current.id != data.expected_revision_id:
        raise HTTPException(409, 'Styl se mezitím změnil. Načtěte jej znovu.')
    content = data.model_dump(exclude={'expected_revision_id'})
    if any(getattr(current, key) != value for key, value in content.items()):
        current = MusicStyleRevision(style_id=style_id, sequence=current.sequence + 1, **content)
        session.add(current); session.flush()
    result = StyleRevisionView.model_validate(current); session.commit(); return result


@router.delete('/{style_id}', status_code=204)
def delete_style(style_id: str, data: CatalogDelete, session: Session = Depends(session_for_request)):
    try: canonical_id(style_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'))
    current = _current(session, style_id, include_deleted=True)
    if current.id != data.expected_revision_id:
        raise HTTPException(409, 'Styl se mezitím změnil. Načtěte jej znovu.')
    style = session.get(MusicStyle, style_id)
    if style.deleted_at is None:
        using = session.execute(text('''SELECT preset.name FROM creation_set_revisions AS preset
            JOIN creation_sets AS catalog ON catalog.id = preset.set_id
            JOIN music_style_revisions AS used ON used.id = preset.style_revision_id
            WHERE used.style_id = :id AND catalog.deleted_at IS NULL AND preset.enabled = 1
              AND preset.sequence = (SELECT MAX(sequence) FROM creation_set_revisions WHERE set_id = catalog.id)
            ORDER BY preset.name LIMIT 1'''), {'id': style_id}).scalar_one_or_none()
        if using is not None:
            raise HTTPException(409, f'Styl používá aktivní předvolba „{using}“. Nejprve v ní vyberte jiný styl nebo ji pozastavte.')
        pending = session.execute(text('''SELECT 1 FROM song_wizard_runs AS run
            JOIN music_style_revisions AS used ON used.id = json_extract(run.settings, '$.style_revision_id')
            WHERE used.style_id = :id AND run.stage != 'queued' AND run.error IS NULL LIMIT 1'''), {'id': style_id}).first()
        if pending:
            raise HTTPException(409, 'Styl používá rozpracovaná skladba v průvodci.')
        style.deleted_at = utc_now()
    session.commit()
    return Response(status_code=204)


def update_style_with_revision_id(style_id: str, data, session: Session) -> StyleRevisionView:
    """Atomically create or replay an agent-selected immutable revision."""
    session.execute(text('BEGIN IMMEDIATE'))
    content = data.model_dump(exclude={'expected_revision_id', 'request_revision_id'})
    existing = session.get(MusicStyleRevision, data.request_revision_id)
    if existing is not None:
        predecessor = session.scalar(select(MusicStyleRevision).where(
            MusicStyleRevision.style_id == style_id, MusicStyleRevision.sequence == existing.sequence - 1))
        if (existing.style_id != style_id or predecessor is None or predecessor.id != data.expected_revision_id
                or any(getattr(existing, key) != value for key, value in content.items())):
            raise HTTPException(409, 'Identifikátor verze již patří jinému zadání.')
        result = StyleRevisionView.model_validate(existing); session.commit(); return result
    current = _current(session, style_id)
    if current.id != data.expected_revision_id:
        raise HTTPException(409, 'Styl se mezitím změnil. Načtěte jej znovu.')
    revision = MusicStyleRevision(id=data.request_revision_id, style_id=style_id,
                                  sequence=current.sequence + 1, **content)
    session.add(revision); session.flush()
    result = StyleRevisionView.model_validate(revision); session.commit(); return result


@router.post('/{style_id}/duplicate', response_model=StyleRevisionView, status_code=201)
def duplicate_style(style_id: str, data: StyleDuplicate, session: Session = Depends(session_for_request)):
    try: canonical_id(style_id)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'))
    current = _current(session, style_id)
    if current.id != data.expected_revision_id:
        raise HTTPException(409, 'Styl se mezitím změnil. Načtěte jej znovu.')
    content = StyleContent(name=data.name, description=current.description, instruction=current.instruction, enabled=True)
    revision = _new(session, data.id, content)
    result = StyleRevisionView.model_validate(revision); session.commit(); return result
