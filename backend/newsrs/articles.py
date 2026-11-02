"""Locally stored feed entries and explicit editorial decisions."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import Article, ArticleDecision, Feed

router = APIRouter(prefix="/api/v1/articles", tags=["articles"])
Decision = Literal["selected", "rejected", "deferred"]
DecisionFilter = Literal["selected", "rejected", "deferred", "unreviewed"]


class ArticleView(BaseModel):
    id: str
    feed_id: str
    feed_title: str
    title: str
    url: str | None
    summary: str | None
    published_at: datetime | None
    decision: Decision | None


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Decision


class BulkDecisionInput(DecisionInput):
    article_ids: list[str] = Field(min_length=1, max_length=100)


class BulkDecisionResult(BaseModel):
    changed: int


@router.get("", response_model=list[ArticleView])
def list_articles(limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000),
                  decision: DecisionFilter | None = None, feed_id: str | None = Query(default=None, max_length=36),
                  q: str | None = Query(default=None, max_length=200),
                  session: Session = Depends(session_for_request)):
    latest = (select(ArticleDecision.decision)
              .where(ArticleDecision.article_id == Article.id)
              .order_by(text("article_decisions.rowid DESC"))
              .limit(1).scalar_subquery())
    query = select(Article, Feed.title, latest).join(Feed, Feed.id == Article.feed_id)
    if decision == "unreviewed":
        query = query.where(latest.is_(None))
    elif decision is not None:
        query = query.where(latest == decision)
    if feed_id:
        query = query.where(Article.feed_id == feed_id)
    if q and (search := q.strip().casefold()):
        query = query.where(or_(func.newsrs_casefold(Article.title).contains(search, autoescape=True),
                                func.newsrs_casefold(Article.summary).contains(search, autoescape=True),
                                func.newsrs_casefold(Feed.title).contains(search, autoescape=True)))
    rows = session.execute(query.order_by(Article.published_at.desc().nullslast(), Article.created_at.desc(), Article.id)
                           .offset(offset).limit(limit))
    return [ArticleView(id=article.id, feed_id=article.feed_id, feed_title=title, title=article.title,
                        url=article.url, summary=article.summary, published_at=article.published_at,
                        decision=decision) for article, title, decision in rows]


@router.post("/{article_id}/decision", response_model=ArticleView)
def decide(article_id: str, data: DecisionInput, session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN IMMEDIATE"))
    article = session.get(Article, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="Zpráva nebyla nalezena.")
    latest = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article_id)
                            .order_by(text("article_decisions.rowid DESC")).limit(1))
    if latest is None or latest.decision != data.decision:
        session.add(ArticleDecision(article_id=article_id, decision=data.decision))
    feed = session.get(Feed, article.feed_id)
    result = ArticleView(id=article.id, feed_id=article.feed_id, feed_title=feed.title,
                         title=article.title, url=article.url, summary=article.summary,
                         published_at=article.published_at, decision=data.decision)
    session.commit()
    return result


@router.post("/decisions", response_model=BulkDecisionResult)
def decide_many(data: BulkDecisionInput, session: Session = Depends(session_for_request)):
    ids = list(dict.fromkeys(data.article_ids))
    if any(not item or len(item) > 36 for item in ids):
        raise HTTPException(status_code=422, detail="Neplatný identifikátor zprávy.")
    session.execute(text("BEGIN IMMEDIATE"))
    found = set(session.scalars(select(Article.id).where(Article.id.in_(ids))))
    if found != set(ids):
        raise HTTPException(status_code=404, detail="Některá zpráva nebyla nalezena. Žádné rozhodnutí se neuložilo.")
    changed = 0
    for article_id in ids:
        latest = session.scalar(select(ArticleDecision.decision).where(ArticleDecision.article_id == article_id)
                                .order_by(text("article_decisions.rowid DESC")).limit(1))
        if latest != data.decision:
            session.add(ArticleDecision(article_id=article_id, decision=data.decision))
            changed += 1
    session.commit()
    return BulkDecisionResult(changed=changed)
