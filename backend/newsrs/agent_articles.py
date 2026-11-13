"""Version-fenced agent editorial decisions; no feed instructions are trusted."""
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.article_revisions import latest_revision
from newsrs.models import Article, ArticleAgentDecision, ArticleAutoSelection, ArticleDecision

Decision = Literal['selected', 'rejected', 'deferred']
MAX_SEQUENCE = 2**31 - 1


class AgentDecisionInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    decision: Decision
    expected_revision_id: str
    expected_sequence: int = Field(ge=0, lt=MAX_SEQUENCE)

    @field_validator('expected_revision_id')
    @classmethod
    def canonical_revision(cls, value: str):
        try:
            if str(UUID(value)) != value:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise ValueError('Neplatná verze zprávy.') from None
        return value


class ArticleDecisionContext(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    article_id: str
    title: str
    revision_id: str | None
    decision: Decision | None
    sequence: int
    origin: Literal['manual', 'automatic', 'agent'] | None
    stale: bool


class AgentDecisionResult(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    context: ArticleDecisionContext
    changed: bool


def _load(session: Session, article_id: str):
    article = session.get(Article, article_id)
    if article is None:
        raise HTTPException(404, 'Zpráva nebyla nalezena.')
    revision = latest_revision(session, article_id)
    last = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article_id)
                          .order_by(ArticleDecision.sequence.desc()).limit(1))
    return article, revision, last


def _context(session: Session, article: Article, revision, last) -> ArticleDecisionContext:
    origin = None
    if last:
        origin = ('automatic' if session.get(ArticleAutoSelection, last.id) else
                  'agent' if session.get(ArticleAgentDecision, last.id) else 'manual')
    return ArticleDecisionContext(article_id=article.id, title=article.title, revision_id=revision.id if revision else None,
        decision=last.decision if last else None, sequence=last.sequence if last else 0, origin=origin,
        stale=bool(last and (revision is None or last.revision_id != revision.id)))


def read_context(article_id: str, session: Session) -> ArticleDecisionContext:
    session.execute(text('BEGIN'))
    return _context(session, *_load(session, article_id))


def _decide_locked(article_id: str, data: AgentDecisionInput, session: Session) -> AgentDecisionResult:
    article, revision, last = _load(session, article_id)
    if (revision is None or revision.id != data.expected_revision_id
            or (last.sequence if last else 0) != data.expected_sequence):
        raise HTTPException(409, 'Zpráva nebo rozhodnutí se změnily. Načtěte stav znovu.')
    if last and last.decision == data.decision and last.revision_id == revision.id and session.get(ArticleAgentDecision, last.id):
        result = AgentDecisionResult(context=_context(session, article, revision, last), changed=False)
    else:
        decision = ArticleDecision(article_id=article.id, revision_id=revision.id,
                                   sequence=(last.sequence if last else 0) + 1, decision=data.decision)
        session.add(decision); session.flush()
        session.add(ArticleAgentDecision(decision_id=decision.id)); session.flush()
        result = AgentDecisionResult(context=_context(session, article, revision, decision), changed=True)
    return result


def decide(article_id: str, data: AgentDecisionInput, session: Session) -> AgentDecisionResult:
    session.execute(text('BEGIN IMMEDIATE'))
    from newsrs.agent_article_review import policy
    if policy(session)['mode'] != 'direct':
        raise HTTPException(409, 'Rozhodnutí vyžaduje uživatelskou kontrolu; vytvořte žádost.')
    result = _decide_locked(article_id, data, session)
    session.commit()
    return result
