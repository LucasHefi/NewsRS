"""Scoped, bounded shared-login history; session references are not credentials."""
from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

class Event(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:int=Field(ge=1,le=2**53-1)
    created_at:str=Field(min_length=1,max_length=40)
    action:Literal['login_accepted','login_rejected','login_limited','login_error','logout']
    session_ref:str|None=Field(pattern=r'^[0-9a-f]{32}$')
    @field_validator('created_at')
    @classmethod
    def utc_time(cls,value):
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.utcoffset()!=timezone.utc.utcoffset(parsed) or parsed.isoformat(timespec='microseconds').replace('+00:00','Z')!=value:
            raise ValueError('Invalid timestamp')
        return value
    @model_validator(mode='after')
    def coherent(self):
        if (self.session_ref is not None)!=(self.action in ('login_accepted','logout')):raise ValueError('Invalid session reference')
        return self

class Page(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    events:list[Event]=Field(max_length=100)
    next_before:int|None=Field(ge=1,le=2**53-1)
    @model_validator(mode='after')
    def coherent(self):
        ids=[event.id for event in self.events]
        if ids!=sorted(set(ids),reverse=True):raise ValueError('Invalid event order')
        if self.next_before is not None and (not ids or self.next_before!=ids[-1]):raise ValueError('Invalid cursor')
        return self
