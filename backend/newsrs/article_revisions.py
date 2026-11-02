"""Keep immutable snapshots for editorial decisions and source provenance."""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from newsrs.models import Article, ArticleRevision

FIELDS = ("external_id", "url", "title", "summary", "published_at")


def latest_revision(session: Session, article_id: str) -> ArticleRevision | None:
    return session.scalar(select(ArticleRevision).where(ArticleRevision.article_id == article_id)
                          .order_by(ArticleRevision.sequence.desc()).limit(1))


def snapshot(session: Session, article: Article, *, inferred: bool = False) -> ArticleRevision:
    sequence = (session.scalar(select(func.max(ArticleRevision.sequence)).where(ArticleRevision.article_id == article.id)) or 0) + 1
    revision = ArticleRevision(article_id=article.id, sequence=sequence, inferred=inferred,
                               **{field: getattr(article, field) for field in FIELDS})
    session.add(revision)
    session.flush()
    return revision


def ensure_current_revision(session: Session, article: Article) -> ArticleRevision:
    previous = latest_revision(session, article.id)
    if previous is None or any(getattr(previous, field) != getattr(article, field) for field in FIELDS):
        return snapshot(session, article)
    return previous
