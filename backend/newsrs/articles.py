"""Locally stored feed entries and explicit editorial decisions."""
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.article_revisions import ensure_current_revision
from newsrs.models import Article, ArticleAgentDecision, ArticleAutoSelection, ArticleDecision, ArticleRevision, Feed
from newsrs.selection_rule_schema import decode_terms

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
    decision_origin: Literal['manual', 'automatic', 'agent'] | None = None
    decision_stale: bool
    current_revision_id: str | None
    decision_sequence: int = 0


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Decision
    expected_revision_id: str | None = Field(default=None, min_length=1, max_length=36)
    expected_decision_sequence: int | None = Field(default=None, ge=0, strict=True)


class BulkDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Decision
    article_ids: list[str] = Field(min_length=1, max_length=100)
    expected_revisions: dict[str, str] | None = Field(default=None, max_length=100)
    expected_decision_sequences: dict[str, Annotated[int, Field(ge=0, strict=True)]] | None = Field(default=None, max_length=100)

    @model_validator(mode='after')
    def check_expected_revisions(self):
        if self.expected_revisions is not None and (set(self.expected_revisions) != set(self.article_ids)
                or any(not key or len(key) > 36 or not value or len(value) > 36
                       for key, value in self.expected_revisions.items())):
            raise ValueError('Ověřte verze všech označených zpráv.')
        if self.expected_decision_sequences is not None and set(self.expected_decision_sequences) != set(self.article_ids):
            raise ValueError('Ověřte rozhodnutí všech označených zpráv.')
        return self


class BulkDecisionResult(BaseModel):
    changed: int


class RevisionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    sequence: int
    title: str
    summary: str | None
    url: str | None
    published_at: datetime | None
    captured_at: datetime
    inferred: bool


class DecisionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    sequence: int
    revision_id: str | None
    decision: Decision
    created_at: datetime
    origin: Literal['manual', 'automatic', 'agent'] = 'manual'
    rule_revision: int | None = None
    terms: list[str] | None = None
    matched_term: str | None = None
    max_age_hours: int | None = None


class HistoryView(BaseModel):
    revisions: list[RevisionView]
    decisions: list[DecisionView]


@router.get("", response_model=list[ArticleView])
def list_articles(limit: int = Query(default=100, ge=1, le=200), offset: int = Query(default=0, ge=0, le=1000000),
                  decision: DecisionFilter | None = None, feed_id: str | None = Query(default=None, max_length=36),
                  q: str | None = Query(default=None, max_length=200),
                  article_id: Annotated[str | None, Query(max_length=36)] = None, current_only: bool = False,
                  session: Session = Depends(session_for_request)):
    latest = (select(ArticleDecision.decision)
              .where(ArticleDecision.article_id == Article.id)
              .order_by(ArticleDecision.sequence.desc())
              .limit(1).scalar_subquery())
    latest_id = (select(ArticleDecision.id).where(ArticleDecision.article_id == Article.id)
                 .order_by(ArticleDecision.sequence.desc()).limit(1).scalar_subquery())
    decided_revision = (select(ArticleDecision.revision_id).where(ArticleDecision.article_id == Article.id)
                        .order_by(ArticleDecision.sequence.desc()).limit(1).scalar_subquery())
    current_revision = (select(ArticleRevision.id).where(ArticleRevision.article_id == Article.id)
                        .order_by(ArticleRevision.sequence.desc()).limit(1).scalar_subquery())
    latest_sequence = (select(ArticleDecision.sequence).where(ArticleDecision.article_id == Article.id)
                       .order_by(ArticleDecision.sequence.desc()).limit(1).scalar_subquery())
    query = select(Article, Feed.title, latest, decided_revision, current_revision, latest_id, latest_sequence).join(Feed, Feed.id == Article.feed_id)
    if decision == "unreviewed":
        query = query.where(latest.is_(None))
    elif decision is not None:
        query = query.where(latest == decision)
    if current_only:
        query = query.where(decided_revision.is_not(None), decided_revision == current_revision)
    if feed_id:
        query = query.where(Article.feed_id == feed_id)
    if article_id:
        query = query.where(Article.id == article_id)
    if q and (search := q.strip().casefold()):
        query = query.where(or_(func.newsrs_casefold(Article.title).contains(search, autoescape=True),
                                func.newsrs_casefold(Article.summary).contains(search, autoescape=True),
                                func.newsrs_casefold(Feed.title).contains(search, autoescape=True)))
    rows = list(session.execute(query.order_by(Article.published_at.desc().nullslast(), Article.created_at.desc(), Article.id)
                                .offset(offset).limit(limit)))
    decision_ids = [row[5] for row in rows if row[5] is not None]
    automatic = set(session.scalars(select(ArticleAutoSelection.decision_id).where(ArticleAutoSelection.decision_id.in_(decision_ids))))
    agent = set(session.scalars(select(ArticleAgentDecision.decision_id).where(ArticleAgentDecision.decision_id.in_(decision_ids))))
    return [ArticleView(id=article.id, feed_id=article.feed_id, feed_title=title, title=article.title,
                        url=article.url, summary=article.summary, published_at=article.published_at,
                        decision=decision, decision_stale=decision is not None and (decided is None or current is None or decided != current),
                        decision_origin=('automatic' if decision_id in automatic else 'agent' if decision_id in agent else 'manual') if decision else None,
                        current_revision_id=current, decision_sequence=sequence or 0)
            for article, title, decision, decided, current, decision_id, sequence in rows]


@router.get("/{article_id}/history", response_model=HistoryView)
def article_history(article_id: str, session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN"))
    if session.get(Article, article_id) is None:
        raise HTTPException(status_code=404, detail="Zpráva nebyla nalezena.")
    revisions = list(session.scalars(select(ArticleRevision).where(ArticleRevision.article_id == article_id)
                                     .order_by(ArticleRevision.sequence)))
    decisions = list(session.scalars(select(ArticleDecision).where(ArticleDecision.article_id == article_id)
                                     .order_by(ArticleDecision.sequence)))
    events = {event.decision_id: event for event in session.scalars(
        select(ArticleAutoSelection).join(ArticleDecision, ArticleDecision.id == ArticleAutoSelection.decision_id)
        .where(ArticleDecision.article_id == article_id))}
    agents = set(session.scalars(select(ArticleAgentDecision.decision_id)
        .join(ArticleDecision, ArticleDecision.id == ArticleAgentDecision.decision_id)
        .where(ArticleDecision.article_id == article_id)))
    result = []
    for decision in decisions:
        item = DecisionView.model_validate(decision)
        if event := events.get(decision.id):
            item.origin = 'automatic'; item.rule_revision = event.rule_revision
            item.terms = decode_terms(event.terms_json); item.matched_term = event.matched_term
            item.max_age_hours = event.max_age_hours
        elif decision.id in agents:
            item.origin = 'agent'
        result.append(item)
    return HistoryView(revisions=revisions, decisions=result)


@router.post("/{article_id}/decision", response_model=ArticleView)
def decide(article_id: str, data: DecisionInput, session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN IMMEDIATE"))
    article = session.get(Article, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="Zpráva nebyla nalezena.")
    revision = ensure_current_revision(session, article)
    if data.expected_revision_id is not None and revision.id != data.expected_revision_id:
        raise HTTPException(409, 'Znění zprávy se změnilo. Obnovte zprávy a rozhodněte znovu.')
    latest = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article_id)
                            .order_by(ArticleDecision.sequence.desc()).limit(1))
    sequence = latest.sequence if latest else 0
    if data.expected_decision_sequence is not None and data.expected_decision_sequence != sequence:
        raise HTTPException(409, 'Rozhodnutí o zprávě se změnilo. Obnovte zprávy a rozhodněte znovu.')
    if latest is None or latest.decision != data.decision or latest.revision_id != revision.id or session.get(ArticleAutoSelection, latest.id) is not None or session.get(ArticleAgentDecision, latest.id) is not None:
        sequence += 1
        session.add(ArticleDecision(article_id=article_id, sequence=sequence,
                                    revision_id=revision.id, decision=data.decision))
    feed = session.get(Feed, article.feed_id)
    result = ArticleView(id=article.id, feed_id=article.feed_id, feed_title=feed.title,
                         title=article.title, url=article.url, summary=article.summary,
                         published_at=article.published_at, decision=data.decision, decision_stale=False,
                         decision_origin='manual',
                         current_revision_id=revision.id, decision_sequence=sequence)
    session.commit()
    return result


@router.post("/decisions", response_model=BulkDecisionResult)
def decide_many(data: BulkDecisionInput, session: Session = Depends(session_for_request)):
    ids = list(dict.fromkeys(data.article_ids))
    if any(not item or len(item) > 36 for item in ids):
        raise HTTPException(status_code=422, detail="Neplatný identifikátor zprávy.")
    session.execute(text("BEGIN IMMEDIATE"))
    found = {article.id: article for article in session.scalars(select(Article).where(Article.id.in_(ids)))}
    if set(found) != set(ids):
        raise HTTPException(status_code=404, detail="Některá zpráva nebyla nalezena. Žádné rozhodnutí se neuložilo.")
    changed = 0
    for article_id in ids:
        revision = ensure_current_revision(session, found[article_id])
        if data.expected_revisions is not None and revision.id != data.expected_revisions[article_id]:
            raise HTTPException(409, 'Některá zpráva se změnila. Žádné rozhodnutí se neuložilo; obnovte zprávy.')
        latest = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article_id)
                                .order_by(ArticleDecision.sequence.desc()).limit(1))
        if data.expected_decision_sequences is not None and data.expected_decision_sequences[article_id] != (latest.sequence if latest else 0):
            raise HTTPException(409, 'Některé rozhodnutí se změnilo. Žádné rozhodnutí se neuložilo; obnovte zprávy.')
        if latest is None or latest.decision != data.decision or latest.revision_id != revision.id or session.get(ArticleAutoSelection, latest.id) is not None or session.get(ArticleAgentDecision, latest.id) is not None:
            session.add(ArticleDecision(article_id=article_id, sequence=(latest.sequence or 0) + 1 if latest else 1,
                                        revision_id=revision.id, decision=data.decision))
            changed += 1
    session.commit()
    return BulkDecisionResult(changed=changed)


@router.get('/{article_id}/cover')
def article_cover(article_id: str, small: bool = False, session: Session = Depends(session_for_request)):
    from newsrs.article_covers import cover_response

    url = session.scalar(select(Article.image_url).where(Article.id == article_id))
    session.rollback()
    if not url:
        raise HTTPException(404, 'Zpráva nemá obrázek.')
    return cover_response(url, small)
