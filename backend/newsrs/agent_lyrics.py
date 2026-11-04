"""Scoped agent edits with explicit source versions and immutable provenance."""
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from newsrs.lyrics import LyricCreate, LyricEdit, _create_lyric, _edit_lyric


def canonical_uuid(value: str) -> str:
    try:
        if str(UUID(value)) != value:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError('Neplatný identifikátor.') from None
    return value


class AgentLyricCreate(LyricCreate):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_key: str = Field(min_length=36, max_length=36)
    _ids = field_validator('article_id', 'article_revision_id', 'request_key')(canonical_uuid)


class AgentLyricEdit(LyricEdit):
    model_config = ConfigDict(extra='forbid', strict=True)
    _id = field_validator('expected_revision_id')(canonical_uuid)


class AgentLyricCreation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    document_id: str
    original_revision_id: str
    current_revision_id: str
    created: bool


class AgentLyricUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    document_id: str
    revision_id: str
    status: Literal['draft', 'approved']
    changed: bool


def create(data: AgentLyricCreate, session: Session) -> AgentLyricCreation:
    payload = data.model_dump(mode='json', exclude={'request_key'})
    digest = sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    lyric, revision_id, created = _create_lyric(data, session, agent_key=data.request_key, request_sha256=digest)
    return AgentLyricCreation(document_id=lyric.id, original_revision_id=revision_id,
                              current_revision_id=lyric.current.id, created=created)


def edit(document_id: str, data: AgentLyricEdit, session: Session) -> AgentLyricUpdate:
    lyric, changed = _edit_lyric(document_id, data, session, agent=True)
    return AgentLyricUpdate(document_id=lyric.id, revision_id=lyric.current.id,
                            status=lyric.current.status, changed=changed)
