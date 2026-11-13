"""Fresh, read-only OBS broker snapshot; no platform delivery inference."""
from datetime import datetime, timezone
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from newsrs import obs_status


class ObservedObs(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    checked_at: str = Field(min_length=1, max_length=64)
    active: bool
    reconnecting: bool
    duration_ms: int = Field(ge=0, le=2**63-1)
    output_bytes: int = Field(ge=0, le=2**63-1)
    skipped_frames: int = Field(ge=0, le=2**63-1)
    total_frames: int = Field(ge=0, le=2**63-1)
    current_scene: str | None = Field(max_length=500)
    width: int = Field(gt=0, le=65536)
    height: int = Field(gt=0, le=65536)
    fps_numerator: int = Field(gt=0, le=1000000)
    fps_denominator: int = Field(gt=0, le=1000000)

    @model_validator(mode='after')
    def consistent_frames(self):
        if self.skipped_frames > self.total_frames: raise ValueError('Neplatný počet snímků.')
        return self


class RenderStats(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    active_fps: float = Field(ge=0, le=1000, allow_inf_nan=False)
    average_render_ms: float = Field(ge=0, le=60000, allow_inf_nan=False)
    render_skipped_frames: int = Field(ge=0, le=2**53-1)
    render_total_frames: int = Field(ge=0, le=2**53-1)
    output_skipped_frames: int = Field(ge=0, le=2**53-1)
    output_total_frames: int = Field(ge=0, le=2**53-1)

    @model_validator(mode='after')
    def consistent_frames(self):
        if self.render_skipped_frames > self.render_total_frames or self.output_skipped_frames > self.output_total_frames:
            raise ValueError('Neplatný počet snímků.')
        return self


class DirectObservedObs(ObservedObs):
    port: int = Field(ge=1, le=65535)
    obs_version: str = Field(min_length=1, max_length=200)
    websocket_version: str = Field(min_length=1, max_length=200)
    scenes: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(max_length=200)
    scenes_truncated: bool
    render_stats: RenderStats | None


class StatusView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    state: Literal['observed', 'unknown']
    source: Literal['local_obs_broker'] = 'local_obs_broker'
    reason: Literal['broker_unavailable','unavailable','authentication','authentication_required','timeout','invalid_response','request_failed','busy','stale'] | None
    obs: ObservedObs | None

    @model_validator(mode='after')
    def consistent(self):
        if self.state == 'unknown' and (self.obs is not None or self.reason is None): raise ValueError('Neplatný neznámý stav.')
        if self.state == 'observed' and (self.obs is None or self.reason is not None): raise ValueError('Neplatný stav OBS.')
        return self


class DirectStatusView(StatusView):
    source: Literal['local_obs_direct'] = 'local_obs_direct'
    obs: DirectObservedObs | None


def unknown(reason, view=StatusView): return view(state='unknown', reason=reason, obs=None)


def fresh_result(result: StatusView) -> StatusView:
    """Never serve an observation whose timestamp is old or implausibly future."""
    if result.state == 'unknown': return result
    try:
        observed = datetime.fromisoformat(result.obs.checked_at.replace('Z','+00:00'))
        if observed.utcoffset() is None: return unknown('invalid_response', type(result))
        if not -5 <= (datetime.now(timezone.utc)-observed).total_seconds() <= 15: return unknown('stale', type(result))
        return result
    except (TypeError, ValueError, AttributeError, OverflowError):
        return unknown('invalid_response', type(result))


async def _read_status(snapshot_call, view):
    try:
        snapshot = await snapshot_call()
        observed = datetime.fromisoformat(snapshot['checked_at'].replace('Z','+00:00'))
        if observed.utcoffset() is None: return unknown('invalid_response', view)
        if not -5 <= (datetime.now(timezone.utc)-observed).total_seconds() <= 15: return unknown('stale', view)
        model = DirectObservedObs if view is DirectStatusView else ObservedObs
        fields = {name:snapshot[name] for name in model.model_fields}
        return fresh_result(view(state='observed', reason=None, obs=model.model_validate(fields)))
    except obs_status.ObsProblem as error:
        return unknown(error.code if error.code in obs_status.MESSAGES else 'invalid_response', view)
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return unknown('invalid_response', view)


async def read_status():
    return await _read_status(obs_status.get_broker_snapshot, StatusView)


async def read_direct_status(data: obs_status.CheckInput):
    async def snapshot():
        return await obs_status.get_snapshot(data.port, data.password.get_secret_value())
    return await _read_status(snapshot, DirectStatusView)
