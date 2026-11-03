"""Validation for the extra, explicitly selected sources of a lyric."""
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AdditionalSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    article_id: str = Field(min_length=36, max_length=36)
    article_revision_id: str = Field(min_length=36, max_length=36)

    @field_validator("article_id", "article_revision_id")
    @classmethod
    def canonical_key(cls, value):
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except (ValueError, AttributeError):
            raise ValueError("Neplatný identifikátor zprávy.") from None
        return value


def ensure_distinct_sources(article_id: str, revision_id: str, extra: list[AdditionalSource]):
    articles = [article_id, *(item.article_id for item in extra)]
    revisions = [revision_id, *(item.article_revision_id for item in extra)]
    if len(set(articles)) != len(articles) or len(set(revisions)) != len(revisions):
        raise ValueError("Každou zprávu lze použít jen jednou.")
