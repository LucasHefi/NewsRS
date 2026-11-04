"""Explicit, temporary configuration for one live VST3 effect."""
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from newsrs.vst3_parameters import normalize_parameters


class LiveParameter(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    id: int = Field(ge=0, le=0xffffffff)
    value: float = Field(ge=0, le=1)


class LiveVst3Config(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    host_path: str = Field(min_length=1, max_length=4096)
    plugin_path: str = Field(min_length=1, max_length=4096)
    class_id: str = Field(pattern=r'^[0-9A-Fa-f]{32}$')
    snapshot_signature: str = Field(pattern=r'^[0-9a-f]{64}$')
    parameters: list[LiveParameter] = Field(default_factory=list, max_length=128)
    on_failure: Literal['stop', 'dry'] = 'stop'
    confirmed: bool

    @field_validator('host_path', 'plugin_path')
    @classmethod
    def valid_path(cls, value):
        if not Path(value).is_absolute() or any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError('Je nutné zadat úplnou cestu.')
        return value

    @field_validator('parameters')
    @classmethod
    def unique_parameters(cls, value):
        normalize_parameters([item.model_dump() for item in value])
        return value
