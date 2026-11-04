"""Read-only, aggregate overview of stored workflow records."""
from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import (
    Article, ArticleDecision, ArticleRevision, Feed, GenerationJob, LyricDocument,
    LyricRevision, MusicArtifact, PlaylistEntry,
)

router = APIRouter(prefix="/api/v1/workflow", tags=["workflow"])


@router.get("/status")
def workflow_status(response: Response, session: Session = Depends(session_for_request)):
    # All counts describe the same SQLite snapshot. They are library-wide
    # records, not a claim that one particular news item has reached every step.
    response.headers["Cache-Control"] = "private, no-store"
    session.execute(text("BEGIN"))
    latest_decision = (select(ArticleDecision.decision).where(ArticleDecision.article_id == Article.id)
                       .order_by(ArticleDecision.sequence.desc()).limit(1).scalar_subquery())
    decided_revision = (select(ArticleDecision.revision_id).where(ArticleDecision.article_id == Article.id)
                        .order_by(ArticleDecision.sequence.desc()).limit(1).scalar_subquery())
    current_revision = (select(ArticleRevision.id).where(ArticleRevision.article_id == Article.id)
                        .order_by(ArticleRevision.sequence.desc()).limit(1).scalar_subquery())
    selected = session.scalar(select(func.count()).select_from(Article).join(Feed, Feed.id == Article.feed_id)
                              .where(latest_decision == "selected", decided_revision.is_not(None),
                                     decided_revision == current_revision))
    latest_lyric_status = (select(LyricRevision.status).where(LyricRevision.document_id == LyricDocument.id)
                           .order_by(LyricRevision.sequence.desc()).limit(1).scalar_subquery())
    approved_lyrics = session.scalar(select(func.count()).select_from(LyricDocument)
                                     .where(latest_lyric_status == "approved"))
    lyric_documents = session.scalar(select(func.count()).select_from(LyricDocument))
    tracks = session.scalar(select(func.count()).select_from(MusicArtifact)
                            .join(GenerationJob, GenerationJob.id == MusicArtifact.job_id)
                            .join(LyricRevision, LyricRevision.id == GenerationJob.lyric_revision_id)
                            .join(LyricDocument, LyricDocument.id == LyricRevision.document_id)
                            .join(ArticleRevision, ArticleRevision.id == LyricDocument.article_revision_id)
                            .where(GenerationJob.status == "succeeded", GenerationJob.result_id == MusicArtifact.id))
    playlist_entries = session.scalar(select(func.count()).select_from(PlaylistEntry))
    return {"selected_articles": selected, "approved_lyrics": approved_lyrics, "lyric_documents": lyric_documents,
            "track_records": tracks, "playlist_entries": playlist_entries}
