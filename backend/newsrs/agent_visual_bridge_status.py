"""Bounded observation of the visual bridge in the matching local UI process."""
import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from newsrs.agent_hls_status import _dataset_tag, _read
from newsrs.music_styles import canonical_id


class Context(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    status: Literal['running', 'stopped']
    port: int | None = Field(ge=1, le=65535)
    epoch: str = Field(pattern=r'^[0-9a-f]{32}$')
    scene_id: str | None
    allow_current: bool | None
    observed_at: float = Field(ge=0, allow_inf_nan=False)

    @field_validator('scene_id')
    @classmethod
    def valid_scene(cls, value):
        return canonical_id(value) if value is not None else None

    @model_validator(mode='after')
    def coherent(self):
        fields = (self.port, self.scene_id, self.allow_current)
        if self.status == 'running' and any(value is None for value in fields):
            raise ValueError('Neúplný stav obrazového mostu.')
        if self.status == 'stopped' and any(value is not None for value in fields):
            raise ValueError('Neplatný stav obrazového mostu.')
        return self


class InternalContext(Context):
    dataset_tag: str = Field(pattern=r'^[0-9a-f]{64}$')


def context() -> Context:
    value = _read('/api/v1/obs/visual-bridge/agent-context', InternalContext)
    if value.dataset_tag != _dataset_tag() or not 0 <= time.time() - value.observed_at <= 9:
        raise HTTPException(409, 'Místní rozhraní používá jiná data nebo jeho stav zastaral.')
    return Context.model_validate(value.model_dump(exclude={'dataset_tag'}))
