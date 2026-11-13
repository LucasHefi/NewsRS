"""Bounded, cursor-based article revision and editorial decision history."""
from datetime import datetime
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.models import Article, ArticleAgentDecision, ArticleAutoSelection, ArticleDecision, ArticleRevision
from newsrs.music_styles import canonical_id
from newsrs.selection_rule_schema import clean_terms, decode_terms


class RevisionSummary(BaseModel):
    model_config=ConfigDict(extra='forbid',from_attributes=True,strict=True)
    id:str
    sequence:int=Field(ge=1,le=2**31-1)
    title:str
    captured_at:datetime
    inferred:bool
    _id=field_validator('id')(canonical_id)

class Revision(RevisionSummary):
    summary:str|None
    url:str|None
    published_at:datetime|None

class RevisionDetail(Revision):
    article_id:str
    _article_id=field_validator('article_id')(canonical_id)

class Decision(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    sequence:int=Field(ge=1,le=2**31-1)
    revision_id:str|None
    decision:Literal['selected','rejected','deferred']
    created_at:datetime
    origin:Literal['manual','automatic','agent']
    rule_revision:int|None=Field(default=None,ge=1,le=2**31-1)
    terms:list[str]|None=Field(default=None,max_length=10)
    matched_term:str|None=Field(default=None,max_length=80)
    max_age_hours:int|None=Field(default=None,ge=1,le=720)
    @field_validator('revision_id')
    @classmethod
    def validate_revision(cls,value):return canonical_id(value) if value is not None else None
    @model_validator(mode='after')
    def provenance(self):
        if self.origin=='automatic':
            if self.rule_revision is None or self.terms is None:raise ValueError('Incomplete automatic provenance')
            if clean_terms(self.terms)!=self.terms or (self.terms and self.matched_term not in self.terms) or (not self.terms and self.matched_term is not None):
                raise ValueError('Invalid automatic provenance')
        elif any(value is not None for value in (self.rule_revision,self.terms,self.matched_term,self.max_age_hours)):
            raise ValueError('Unexpected automatic provenance')
        return self

class RevisionPage(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    article_id:str
    items:list[RevisionSummary]=Field(max_length=25)
    next_after:int|None=Field(default=None,ge=1,le=2**31-1)
    _id=field_validator('article_id')(canonical_id)

class DecisionPage(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    article_id:str
    items:list[Decision]=Field(max_length=25)
    next_after:int|None=Field(default=None,ge=1,le=2**31-1)
    _id=field_validator('article_id')(canonical_id)


def _check_article(session,article_id):
    session.execute(text('BEGIN'))
    if session.get(Article,article_id) is None:raise HTTPException(404,'Zpráva nebyla nalezena.')


def revisions(article_id:str,after:int,limit:int,session:Session):
    _check_article(session,article_id)
    rows=list(session.execute(select(ArticleRevision.id,ArticleRevision.sequence,ArticleRevision.title,ArticleRevision.captured_at,ArticleRevision.inferred)
                              .where(ArticleRevision.article_id==article_id,ArticleRevision.sequence>after)
                              .order_by(ArticleRevision.sequence).limit(limit+1)).mappings())
    return RevisionPage(article_id=article_id,items=[RevisionSummary.model_validate(row) for row in rows[:limit]],
                        next_after=rows[limit-1]['sequence'] if len(rows)>limit else None)


def revision(article_id:str,revision_id:str,session:Session):
    _check_article(session,article_id)
    row=session.scalar(select(ArticleRevision).where(ArticleRevision.article_id==article_id,ArticleRevision.id==revision_id))
    if row is None:raise HTTPException(404,'Verze zprávy nebyla nalezena.')
    return RevisionDetail(article_id=article_id,**Revision.model_validate(row).model_dump())


def decisions(article_id:str,after:int,limit:int,session:Session):
    _check_article(session,article_id)
    rows=list(session.execute(select(ArticleDecision,ArticleAutoSelection,ArticleAgentDecision,ArticleRevision.article_id)
        .outerjoin(ArticleAutoSelection,ArticleAutoSelection.decision_id==ArticleDecision.id)
        .outerjoin(ArticleAgentDecision,ArticleAgentDecision.decision_id==ArticleDecision.id)
        .outerjoin(ArticleRevision,ArticleRevision.id==ArticleDecision.revision_id)
        .where(ArticleDecision.article_id==article_id,ArticleDecision.sequence>after)
        .order_by(ArticleDecision.sequence).limit(limit+1)))
    items=[]
    for decision,automatic,agent,revision_article_id in rows[:limit]:
        if automatic is not None and agent is not None:raise ValueError('Conflicting provenance')
        if decision.revision_id is not None and revision_article_id!=article_id:raise ValueError('Revision belongs to another article')
        values={'sequence':decision.sequence,'revision_id':decision.revision_id,'decision':decision.decision,
                'created_at':decision.created_at,'origin':'automatic' if automatic else 'agent' if agent else 'manual'}
        if automatic:
            values.update(rule_revision=automatic.rule_revision,terms=decode_terms(automatic.terms_json),
                          matched_term=automatic.matched_term,max_age_hours=automatic.max_age_hours)
        items.append(Decision.model_validate(values))
    return DecisionPage(article_id=article_id,items=items,next_after=rows[limit-1][0].sequence if len(rows)>limit else None)
