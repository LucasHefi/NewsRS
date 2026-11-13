"""Explicit per-feed automatic selection for newly imported RSS entries."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.feeds import get_feed, session_for_request
from newsrs.models import Article, ArticleAutoSelection, ArticleDecision, FeedSelectionRule, utc_now
from newsrs.selection_rule_schema import MAX_AGE_HOURS, MAX_REVISION, clean_terms, decode_terms, encode_terms

router = APIRouter(prefix='/api/v1/feeds', tags=['feeds'])


class SelectionRuleInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool
    terms: list[str] = Field(max_length=10)
    max_age_hours: int | None = Field(ge=1, le=MAX_AGE_HOURS)
    expected_revision: int = Field(ge=0, le=MAX_REVISION)

    @field_validator('terms')
    @classmethod
    def validate_terms(cls, value):
        return clean_terms(value)


class SelectionRuleView(BaseModel):
    enabled: bool
    terms: list[str]
    max_age_hours: int | None
    revision: int
    updated_at: datetime | None


def view(rule: FeedSelectionRule | None) -> SelectionRuleView:
    if rule is None:
        return SelectionRuleView(enabled=False, terms=[], max_age_hours=24, revision=0, updated_at=None)
    return SelectionRuleView(enabled=rule.enabled, terms=decode_terms(rule.terms_json), max_age_hours=rule.max_age_hours,
                             revision=rule.revision, updated_at=rule.updated_at)


@router.get('/{feed_id}/selection-rule', response_model=SelectionRuleView)
def get_rule(feed_id: str, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    get_feed(session, feed_id)
    return view(session.get(FeedSelectionRule, feed_id))


@router.put('/{feed_id}/selection-rule', response_model=SelectionRuleView)
def put_rule(feed_id: str, data: SelectionRuleInput, response: Response, session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    result = put_rule_locked(feed_id, data, session)
    session.commit()
    return result


def put_rule_locked(feed_id: str, data: SelectionRuleInput, session: Session):
    """Apply selection validation within the caller's existing write transaction."""
    get_feed(session, feed_id)
    rule = session.get(FeedSelectionRule, feed_id)
    if (rule.revision if rule else 0) != data.expected_revision:
        raise HTTPException(409, 'Pravidlo se mezitím změnilo. Načtěte jej znovu.')
    encoded = encode_terms(data.terms)
    if rule is None:
        rule = FeedSelectionRule(feed_id=feed_id, enabled=data.enabled, terms_json=encoded,
                                 max_age_hours=data.max_age_hours, revision=1, updated_at=utc_now())
        session.add(rule)
    elif (rule.enabled, rule.terms_json, rule.max_age_hours) != (data.enabled, encoded, data.max_age_hours):
        if rule.revision >= MAX_REVISION:
            raise HTTPException(409, 'Pravidlo již nelze měnit: byl dosažen limit verzí.')
        rule.enabled = data.enabled; rule.terms_json = encoded; rule.max_age_hours = data.max_age_hours
        rule.revision += 1; rule.updated_at = utc_now()
    session.flush()
    return view(rule)


def select_new_article(session: Session, rule: FeedSelectionRule | None, article: Article,
                       revision_id: str, now: datetime) -> bool:
    """Only called for a newly inserted, unambiguous observation inside refresh's transaction."""
    if rule is None or not rule.enabled:
        return False
    if rule.max_age_hours is not None:
        published = article.published_at
        if published is None or published.tzinfo is None or published.utcoffset() is None:
            return False
        age = now.astimezone(timezone.utc) - published.astimezone(timezone.utc)
        if age < timedelta(0) or age > timedelta(hours=rule.max_age_hours):
            return False
    terms = decode_terms(rule.terms_json)
    haystack = (article.title + '\n' + (article.summary or '')).casefold()
    matched = next((term for term in terms if term.casefold() in haystack), None)
    if terms and matched is None:
        return False
    decision = ArticleDecision(article_id=article.id, sequence=1, revision_id=revision_id, decision='selected')
    session.add(decision); session.flush()
    session.add(ArticleAutoSelection(decision_id=decision.id, rule_revision=rule.revision,
        terms_json=rule.terms_json, max_age_hours=rule.max_age_hours, matched_term=matched))
    return True
