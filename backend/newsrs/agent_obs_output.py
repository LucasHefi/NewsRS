"""Read only the bounded OBS output profile using separately configured credentials."""
from datetime import datetime, timezone
import os
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError, field_validator, model_validator
from newsrs import obs_output_inspect
from newsrs.obs_status import CheckInput, ObsProblem


class Unsupported(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    supported: Literal[False]

    @field_validator('supported', mode='before')
    @classmethod
    def boolean_only(cls,value):
        if type(value) is not bool: raise ValueError('Invalid support flag')
        return value


class OutputProfile(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    supported: Literal[True]
    mode: Literal['simple','advanced','unknown']
    obs_version: str | None = Field(pattern=r'^[0-9]{1,3}(?:\.[0-9]{1,3}){1,3}$')
    encoder: Literal['x264','nvenc','other'] | None
    video_codec: Literal['h264','hevc','av1'] | None
    video_kbps: int | None = Field(ge=1,le=1000000)
    audio_codec: Literal['aac','opus'] | None
    audio_kbps: int | None = Field(ge=1,le=10000)
    audio_track: int | None = Field(ge=1,le=6)
    audio_sample_rate: int | None = Field(ge=8000,le=384000)
    audio_channels: Literal[1,2] | None
    multitrack_video: bool | None
    observed_at: str = Field(min_length=1,max_length=64)

    @field_validator('supported', mode='before')
    @classmethod
    def boolean_only(cls,value):
        if type(value) is not bool: raise ValueError('Invalid support flag')
        return value

    @field_validator('observed_at')
    @classmethod
    def timestamp(cls,value):
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.utcoffset() is None: raise ValueError('Invalid timestamp')
        return value

    @model_validator(mode='after')
    def consistent(self):
        if (self.mode=='advanced' and self.video_kbps is not None) or (self.mode=='simple' and self.audio_track is not None):
            raise ValueError('Output profile values do not match the observation mode')
        return self


View=OutputProfile | Unsupported
adapter=TypeAdapter(View)


def require_fresh(value: View) -> View:
    if isinstance(value, OutputProfile):
        observed=datetime.fromisoformat(value.observed_at.replace('Z','+00:00'))
        if not -5 <= (datetime.now(timezone.utc)-observed).total_seconds() <= 30:
            raise ValueError('Observation is stale')
    return value


def connection():
    port=os.environ.get('NEWSRS_AGENT_OBS_OUTPUT_PORT','')
    password=os.environ.get('NEWSRS_AGENT_OBS_OUTPUT_PASSWORD','')
    try:
        if not port.isascii() or not port.isdecimal() or len(port)>5: raise ValueError
        return CheckInput(port=int(port),password=SecretStr(password))
    except (ValueError,ValidationError):
        raise HTTPException(503,'Připojení OBS pro čtení profilu není nastavené.') from None


async def inspect():
    config=connection()
    try:
        result=await obs_output_inspect.inspect(config.port,config.password.get_secret_value())
        return require_fresh(adapter.validate_python(result))
    except ObsProblem as exc:
        if exc.code=='profile_changed': raise HTTPException(409,'Profil OBS se během čtení změnil.') from None
        raise HTTPException(502,'Profil OBS se nepodařilo bezpečně načíst.') from None
    except (TypeError,ValueError,OverflowError):
        raise HTTPException(502,'Odpověď OBS nelze ověřit.') from None
