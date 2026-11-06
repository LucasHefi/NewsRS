"""Read-only, separately authorized views of saved visual scenes."""
from uuid import UUID
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from newsrs.visual_media import Item, Overlay, SceneInput


class AgentSceneCreate(SceneInput):
    model_config = ConfigDict(json_schema_extra={'required': [*SceneInput.model_fields, 'confirmed']})
    confirmed: bool

    @model_validator(mode='before')
    @classmethod
    def complete_and_confirmed(cls, value):
        if not isinstance(value, dict) or not set(SceneInput.model_fields).issubset(value) or value.get('confirmed') is not True:
            raise ValueError('Je nutné předat úplnou scénu a potvrzení.')
        return value


class AgentSceneUpdate(AgentSceneCreate):
    model_config = ConfigDict(json_schema_extra={'required': [*SceneInput.model_fields, 'confirmed', 'expected_revision']})
    expected_revision: int = Field(ge=1, le=1000000)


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


class SceneRevisionView(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    scene_id: str = Field(min_length=36, max_length=36)
    sequence: int = Field(ge=1)
    name: str
    created_at: str
    origin: Literal['agent', 'unknown']

    _scene_id = field_validator('scene_id')(SceneView.canonical_scene_id.__func__)


class SceneRevisionDetail(SceneView):
    revision_created_at: str
    origin: Literal['agent', 'unknown']
