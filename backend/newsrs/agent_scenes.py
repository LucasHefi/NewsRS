"""Read-only, separately authorized views of saved visual scenes."""
from uuid import UUID
from pydantic import Field, field_validator

from newsrs.visual_media import Item, Overlay, SceneInput


class SceneItemView(Item):
    title: str
    media_type: str


class SceneOverlayView(Overlay):
    title: str
    media_type: str


class SceneView(SceneInput):
    id: str = Field(min_length=36, max_length=36)
    revision: int = Field(ge=1)
    created_at: str
    updated_at: str
    items: list[SceneItemView] = Field(max_length=100)
    overlays: list[SceneOverlayView] = Field(max_length=10)

    @field_validator('id')
    @classmethod
    def canonical_scene_id(cls, value):
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Neplatný identifikátor scény.') from None
        return value
