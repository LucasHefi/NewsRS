"""Locally stored feed entries and explicit editorial decisions."""
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import Article, ArticleDecision, Feed

router = APIRouter(prefix="/api/v1/articles", tags=["articles"])
Decision = Literal["selected", "rejected", "deferred"]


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


@router.get("", response_model=list[ArticleView])
def list_articles(limit: int = Query(default=100, ge=1, le=200), decision: Decision | None = None,
                  session: Session = Depends(session_for_request)):
    latest = (select(ArticleDecision.decision)
              .where(ArticleDecision.article_id == Article.id)
              .order_by(text("article_decisions.rowid DESC"))
              .limit(1).scalar_subquery())
    query = select(Article, Feed.title, latest).join(Feed, Feed.id == Article.feed_id)
    if decision is not None:
        query = query.where(latest == decision)
    rows = session.execute(query.order_by(Article.published_at.desc().nullslast(), Article.created_at.desc(), Article.id)
                           .limit(limit))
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
