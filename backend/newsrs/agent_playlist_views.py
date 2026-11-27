"""Bounded and validated agent views of the local playlist."""
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PlaylistItemView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    artifact_id: str
    title: str
    source_title: str
    article_title: str
    image_url: str | None = Field(default=None, pattern=r'^/api/v1/articles/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}/cover$')
    style_name: str | None = Field(default=None, max_length=160)
    duration_seconds: float = Field(ge=0, allow_inf_nan=False)
    approved: bool
    source_current: bool
    lyric_current: bool
    file_present: bool

    @field_validator('id', 'artifact_id')
    @classmethod
    def canonical_id(cls, value):
        if str(UUID(value)) != value:
            raise ValueError('Neplatný identifikátor položky.')
        return value


class PlaylistSnapshotView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    revision: int = Field(ge=0, le=2**53-1)
    entries: list[PlaylistItemView] = Field(max_length=1000)

    @model_validator(mode='after')
    def unique_entries(self):
        if len({item.id for item in self.entries}) != len(self.entries) or len({item.artifact_id for item in self.entries}) != len(self.entries):
            raise ValueError('Duplicitní položky playlistu.')
        return self


class PlaylistPreviewView(PlaylistSnapshotView):
    total: int = Field(ge=0, le=1000)
    current_found: bool

    @model_validator(mode='after')
    def consistent_preview(self):
        if len(self.entries) > self.total or (not self.current_found and (self.total or self.entries)):
            raise ValueError('Neplatný souhrn playlistu.')
        return self
