"""User-controlled review of agent editorial decisions, with durable receipts."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session
from newsrs.agent_articles import AgentDecisionInput, _decide_locked, _load
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id

router = APIRouter(prefix='/api/v1/agent-article-reviews', tags=['agent-article-reviews'])
MAX_REQUESTS=10000
MAX_PENDING=100


class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode: Literal['direct','review']
    expected_revision: int=Field(ge=0,lt=2147483647)


class Proposal(AgentDecisionInput):
    request_id: str=Field(min_length=36,max_length=36)
    _id=field_validator('request_id')(canonical_id)


class BatchItem(Proposal):
    article_id: str=Field(min_length=36,max_length=36)
    _article_id=field_validator('article_id')(canonical_id)


class BatchProposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    items: list[BatchItem]=Field(min_length=1,max_length=100)

    @model_validator(mode='after')
    def unique_items(self):
        if len({i.article_id for i in self.items}) != len(self.items) or len({i.request_id for i in self.items}) != len(self.items):
            raise ValueError('Zprávy a žádosti se v dávce nesmí opakovat.')
        return self


class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id: str
    article_id: str
    expected_revision_id: str
    expected_sequence: int = Field(ge=0, lt=2147483647)
    decision: Literal['selected','rejected','deferred']
    policy_revision: int = Field(ge=1, le=2147483647)
    status: Literal['pending','accepted','rejected']
    result_sequence: int | None
    changed: bool | None
    created_at: str
    resolved_at: str | None

    _ids = field_validator('id','article_id','expected_revision_id')(canonical_id)

    @model_validator(mode='after')
    def consistent(self):
        if timestamp(self.created_at) != self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at) != self.resolved_at):
            raise ValueError('Neplatný čas žádosti.')
        if self.status in ('pending','rejected'):
            if self.result_sequence is not None or self.changed is not None or (self.resolved_at is None) != (self.status == 'pending'):
                raise ValueError('Neplatný stav žádosti.')
        elif (self.resolved_at is None or self.changed is None or
              self.result_sequence != self.expected_sequence + int(self.changed) or self.result_sequence < 1):
            raise ValueError('Neplatný výsledek žádosti.')
        return self


class BatchLookup(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_ids: list[str]=Field(min_length=1,max_length=100)

    @field_validator('request_ids')
    @classmethod
    def valid_ids(cls, values):
        for value in values: canonical_id(value)
        if len(set(values)) != len(values): raise ValueError('Identifikátory se nesmí opakovat.')
        return values


class LookupResult(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id: str
    review: Review | None
    _id=field_validator('request_id')(canonical_id)

    @model_validator(mode='after')
    def matches(self):
        if self.review is not None and self.review.id != self.request_id: raise ValueError('Výsledek neodpovídá žádosti.')
        return self


def _now(): return timestamp(datetime.now(timezone.utc).isoformat())


def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_article_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'direct'}


def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_article_requests WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def _view(row):
    value=dict(row)
    if value['changed'] is not None:
        if type(value['changed']) is not int or value['changed'] not in (0,1): raise ValueError
        value['changed']=bool(value['changed'])
    return Review.model_validate(value)


def lookup(identifier,session):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    row=_row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    return _view(row)


def lookup_batch(data: BatchLookup, session: Session):
    statement=text('SELECT * FROM agent_article_requests WHERE id IN :ids').bindparams(bindparam('ids',expanding=True))
    rows=session.execute(statement,{'ids':data.request_ids}).mappings().all()
    found={row['id']:_view(row) for row in rows}
    return [LookupResult(request_id=identifier,review=found.get(identifier)) for identifier in data.request_ids]


def propose(article_id: str, data: Proposal, session: Session):
    session.execute(text('BEGIN IMMEDIATE'))
    result=_propose_locked(article_id,data,session)
    session.commit();return result


def _propose_locked(article_id: str, data: Proposal, session: Session):
    old=_row(session,data.request_id)
    if old:
        if (old['article_id'],old['expected_revision_id'],old['expected_sequence'],old['decision']) != (article_id,data.expected_revision_id,data.expected_sequence,data.decision):
            raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        return _view(old)
    setting=policy(session)
    # Materialize the default direct policy before making its first durable
    # receipt. This gives every receipt a persistent, backup-verifiable policy
    # revision without changing the selected mode.
    if setting['revision'] == 0:
        session.execute(text("INSERT INTO agent_article_policy(id,revision,mode) VALUES(1,1,'direct')"))
        setting = {'revision':1, 'mode':'direct'}
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending FROM agent_article_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (setting['mode']=='review' and (counts['pending'] or 0)>=MAX_PENDING): raise HTTPException(409,'Seznam žádostí je plný.')
    _,revision,last=_load(session,article_id)
    if revision is None or revision.id!=data.expected_revision_id or (last.sequence if last else 0)!=data.expected_sequence:
        raise HTTPException(409,'Zpráva nebo rozhodnutí se změnily. Načtěte stav znovu.')
    session.execute(text('''INSERT INTO agent_article_requests(id,article_id,expected_revision_id,expected_sequence,decision,policy_revision,status,created_at)
        VALUES (:id,:article,:revision,:sequence,:decision,:policy,'pending',:stamp)'''),
        {'id':data.request_id,'article':article_id,'revision':data.expected_revision_id,'sequence':data.expected_sequence,
         'decision':data.decision,'policy':setting['revision'],'stamp':_now()})
    if setting['mode']=='direct':
        _accept_locked(session, _row(session,data.request_id))
    return _view(_row(session,data.request_id))


def propose_batch(data: BatchProposal, session: Session):
    session.execute(text('BEGIN IMMEDIATE'))
    existing=[_row(session,item.request_id) is not None for item in data.items]
    if any(existing) and not all(existing):
        raise HTTPException(409,'Dávka směšuje existující a nové žádosti; ověřte jednotlivé výsledky.')
    results=[_propose_locked(item.article_id,item,session) for item in data.items]
    session.commit();return results


def _accept_locked(session, row):
    result=_decide_locked(row['article_id'],AgentDecisionInput(decision=row['decision'],expected_revision_id=row['expected_revision_id'],expected_sequence=row['expected_sequence']),session)
    updated=session.execute(text("UPDATE agent_article_requests SET status='accepted',result_sequence=:sequence,changed=:changed,resolved_at=:stamp WHERE id=:id AND status='pending'"),
                            {'sequence':result.context.sequence,'changed':int(result.changed),'stamp':_now(),'id':row['id']})
    if updated.rowcount != 1: raise HTTPException(409,'Žádost se mezitím změnila.')


def validate_backup(db):
    policies=db.execute('SELECT * FROM agent_article_policy LIMIT 2').fetchall()
    rows=db.execute('SELECT * FROM agent_article_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(policies)>1 or len(rows)>MAX_REQUESTS: raise ValueError
    revision=0
    if policies:
        p=dict(policies[0]);revision=p['revision']
        if p['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or p['mode'] not in ('direct','review'): raise ValueError
    for row in rows:
        item=_view(row)
        for value in (item.id,item.article_id,item.expected_revision_id):
            if str(UUID(value))!=value: raise ValueError
        if not 0<=item.expected_sequence<2147483647 or not 1<=item.policy_revision<=revision: raise ValueError
        if timestamp(item.created_at)!=item.created_at or (item.resolved_at is not None and timestamp(item.resolved_at)!=item.resolved_at): raise ValueError
        if item.status=='pending' and (item.resolved_at is not None or item.result_sequence is not None or item.changed is not None): raise ValueError
        if item.status=='rejected' and (item.resolved_at is None or item.result_sequence is not None or item.changed is not None): raise ValueError
        if item.status=='accepted' and (item.resolved_at is None or item.changed is None or item.result_sequence!=item.expected_sequence+int(item.changed)): raise ValueError
        source=db.execute('SELECT article_id FROM article_revisions WHERE id=?',(item.expected_revision_id,)).fetchone()
        if not source or source['article_id']!=item.article_id: raise ValueError
        if item.status=='accepted':
            found=db.execute('''SELECT 1 FROM article_decisions d JOIN article_agent_decisions a ON a.decision_id=d.id
                WHERE d.article_id=? AND d.revision_id=? AND d.sequence=? AND d.decision=?''',
                (item.article_id,item.expected_revision_id,item.result_sequence,item.decision)).fetchone()
            if not found: raise ValueError


@router.get('/settings')
def read_settings(response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)


@router.put('/settings')
def update_settings(data: PolicyInput,session: Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision: raise HTTPException(409,'Pravidlo se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_article_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result


@router.get('/requests',response_model=list[Review])
def list_requests(response: Response,status: Literal['pending','accepted','rejected']='pending',
                  limit: int=Query(default=100,ge=1,le=100),session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [_view(row) for row in session.execute(text('SELECT * FROM agent_article_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]


@router.get('/requests/{identifier}',response_model=Review)
def get_request(identifier: str,response: Response,session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier: str,session: Session=Depends(session_for_request)):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='accepted': result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or setting['revision']!=row['policy_revision']:
        raise HTTPException(409,'Žádost nebo pravidlo se změnily; žádost nelze potvrdit.')
    _accept_locked(session, row)
    response=_view(_row(session,identifier));session.commit();return response


@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier: str,session: Session=Depends(session_for_request)):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='accepted': raise HTTPException(409,'Žádost již byla provedena.')
    if row['status']=='pending':
        session.execute(text("UPDATE agent_article_requests SET status='rejected',resolved_at=:stamp WHERE id=:id"),{'id':identifier,'stamp':_now()})
    result=_view(_row(session,identifier));session.commit();return result
