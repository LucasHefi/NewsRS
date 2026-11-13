"""Bounded metadata for unregistered generation results; never approves audio."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from newsrs import orphan_results

UUID = r'^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$'

class Item(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    job_id: str = Field(pattern=UUID)
    title: str
    status: Literal['failed', 'interrupted', 'cancelled']
    file_state: Literal['candidate', 'no_final', 'needs_review']

class Page(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    items: list[Item] = Field(max_length=orphan_results.SCAN_LIMIT)
    scanned: int = Field(ge=0, le=orphan_results.SCAN_LIMIT)
    offset: int = Field(ge=0, le=1000000)
    next_offset: int | None = Field(ge=0, le=1000000)
    truncated: bool

    @model_validator(mode='after')
    def coherent(self):
        if len(self.items) > self.scanned or len({item.job_id for item in self.items}) != len(self.items):
            raise ValueError('Invalid results page')
        if self.next_offset is not None and (self.scanned != orphan_results.SCAN_LIMIT or self.next_offset != self.offset + orphan_results.SCAN_LIMIT or self.truncated):
            raise ValueError('Invalid next page')
        if self.truncated and (self.scanned != orphan_results.SCAN_LIMIT or self.offset + orphan_results.SCAN_LIMIT <= 1000000):
            raise ValueError('Invalid truncation')
        return self

class Partial(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(pattern=r'^[a-f0-9]{64}$')
    file_state: Literal['candidate', 'needs_review']

class Partials(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    items: list[Partial] = Field(max_length=orphan_results.PARTIAL_RESULT_LIMIT)
    truncated: bool

    @model_validator(mode='after')
    def coherent(self):
        ids = [item.id for item in self.items]
        if ids != sorted(set(ids)) or (self.truncated and len(ids) != orphan_results.PARTIAL_RESULT_LIMIT):
            raise ValueError('Invalid partials')
        return self

class CompletedLinks(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    count: int = Field(ge=0, le=orphan_results.PARTIAL_RESULT_LIMIT)
    truncated: bool

    @model_validator(mode='after')
    def coherent(self):
        if self.truncated and self.count != orphan_results.PARTIAL_RESULT_LIMIT:
            raise ValueError('Invalid completed links count')
        return self
