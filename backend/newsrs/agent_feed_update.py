"""Reviewable source configuration updates with durable, version-fenced results."""
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs.alert_history import timestamp
from newsrs.feeds import FeedCreate, FeedUpdate, get_feed, session_for_request, update_feed_locked
from newsrs.models import FeedSelectionRule
from newsrs.music_styles import canonical_id

router = APIRouter(prefix='/api/v1/agent-feed-updates', tags=['agent-feed-updates'])
MAX_REQUESTS = 100000
MAX_PENDING = 100

class PolicyInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['direct','review']
    expected_revision: int = Field(ge=0, lt=2147483647)

class Values(FeedCreate):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool
    refresh_interval_minutes: int | None = Field(ge=5, le=1440)

class Proposal(Values):
    request_id: str
    expected_version: int = Field(ge=0, lt=2147483647)
    expected_rule_revision: int = Field(ge=0, le=2147483647)
    _id = field_validator('request_id')(canonical_id)

class Context(Values):
    feed_id: str
    version: int = Field(ge=0, le=2147483647)
    rule_revision: int = Field(ge=0, le=2147483647)
    rule_enabled: bool
    _id = field_validator('feed_id')(canonical_id)

class Review(Values):
    id: str
    feed_id: str
    expected_version: int = Field(ge=0, lt=2147483647)
    expected_rule_revision: int = Field(ge=0, le=2147483647)
    policy_revision: int = Field(ge=0, le=2147483647)
    status: Literal['pending','accepted','rejected']
    result_version: int | None = Field(ge=0, le=2147483647)
    created_at: str
    resolved_at: str | None
    _ids = field_validator('id','feed_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if timestamp(self.created_at) != self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at) != self.resolved_at): raise ValueError('Invalid time')
        if self.status == 'pending' and (self.result_version is not None or self.resolved_at is not None): raise ValueError('Invalid pending request')
        if self.status == 'rejected' and (self.result_version is not None or self.resolved_at is None): raise ValueError('Invalid rejected request')
        if self.status == 'accepted' and (self.result_version not in (self.expected_version, self.expected_version+1) or self.resolved_at is None): raise ValueError('Invalid accepted request')
        return self

def now(): return timestamp(datetime.now(timezone.utc).isoformat())
def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_feed_update_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def version(session, feed_id):
    return session.execute(text('SELECT version FROM feed_configuration_versions WHERE feed_id=:id'), {'id':feed_id}).scalar_one_or_none() or 0
def context(feed_id, session):
    session.execute(text('BEGIN'))
    feed=get_feed(session, feed_id); rule=session.get(FeedSelectionRule, feed_id)
    return Context(feed_id=feed_id,version=version(session,feed_id),rule_revision=rule.revision if rule else 0,
        rule_enabled=rule.enabled if rule else False,title=feed.title,url=feed.url,enabled=feed.enabled,refresh_interval_minutes=feed.refresh_interval_minutes)
def row(session, identifier):
    return session.execute(text('SELECT * FROM agent_feed_update_requests WHERE id=:id'), {'id':identifier}).mappings().one_or_none()
def view(value):
    item=dict(value)
    if type(item['enabled']) is not int or item['enabled'] not in (0,1): raise ValueError('Invalid enabled')
    item['enabled']=bool(item['enabled']); result=Review.model_validate(item)
    if (result.title,result.url)!=(item['title'],item['url']): raise ValueError('Noncanonical fields')
    return result
def lookup(identifier, session):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    item=row(session,identifier)
    if not item: raise HTTPException(404,'Žádost nebyla nalezena.')
    return view(item)
def check(session, feed_id, expected, rule_revision):
    feed=get_feed(session,feed_id); rule=session.get(FeedSelectionRule,feed_id)
    if version(session,feed_id)!=expected or (rule.revision if rule else 0)!=rule_revision:
        raise HTTPException(409,'Zdroj nebo pravidlo výběru se změnilo; načtěte je znovu.')
    return feed
def apply(session, item):
    feed=check(session,item['feed_id'],item['expected_version'],item['expected_rule_revision'])
    target={key:item[key] for key in ('title','url','enabled','refresh_interval_minutes')}
    target['enabled']=bool(target['enabled'])
    delta={key:value for key,value in target.items() if getattr(feed,key)!=value}
    if delta:
        update_feed_locked(feed.id,FeedUpdate(**delta),session)
        try: session.flush()
        except IntegrityError as exc: raise HTTPException(409,'Zdroj s touto adresou již existuje nebo verzi nelze zvýšit.') from exc
    result=version(session,feed.id)
    if result!=item['expected_version']+int(bool(delta)): raise HTTPException(409,'Verzi zdroje nelze ověřit.')
    session.execute(text("UPDATE agent_feed_update_requests SET status='accepted',result_version=:version,resolved_at=:time WHERE id=:id AND status='pending'"), {'id':item['id'],'version':result,'time':now()})

def submit(feed_id: str, data: Proposal, session: Session):
    session.execute(text('BEGIN IMMEDIATE')); previous=row(session,data.request_id)
    if previous:
        proposed=(feed_id,data.expected_version,data.expected_rule_revision,data.title,data.url,int(data.enabled),data.refresh_interval_minutes)
        stored=tuple(previous[k] for k in ('feed_id','expected_version','expected_rule_revision','title','url','enabled','refresh_interval_minutes'))
        if proposed!=stored: raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=view(previous);session.commit();return result
    check(session,feed_id,data.expected_version,data.expected_rule_revision)
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_feed_update_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING: raise HTTPException(409,'Seznam žádostí je plný.')
    setting=policy(session)
    session.execute(text('''INSERT INTO agent_feed_update_requests(id,feed_id,expected_version,expected_rule_revision,title,url,enabled,refresh_interval_minutes,policy_revision,status,created_at)
        VALUES(:id,:feed,:version,:rule,:title,:url,:enabled,:interval,:policy,'pending',:created)'''),
        {'id':data.request_id,'feed':feed_id,'version':data.expected_version,'rule':data.expected_rule_revision,'title':data.title,'url':data.url,
         'enabled':int(data.enabled),'interval':data.refresh_interval_minutes,'policy':setting['revision'],'created':now()})
    if setting['mode']=='direct': apply(session,row(session,data.request_id))
    result=view(row(session,data.request_id));session.commit();return result

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_feed_update_policy LIMIT 2').fetchall()
    requests=db.execute('SELECT * FROM agent_feed_update_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS: raise ValueError('Too many requests')
    rev=0
    if settings:
        item=dict(settings[0]);rev=item['revision']
        if item['id']!=1 or type(rev) is not int or not 1<=rev<=2147483647 or item['mode'] not in ('review','direct'): raise ValueError('Invalid policy')
    for item in db.execute('SELECT * FROM feed_configuration_versions'):
        canonical_id(item['feed_id'])
        if type(item['version']) is not int or not 1<=item['version']<=2147483647: raise ValueError('Invalid version')
    for item in requests:
        result=view(item)
        if result.policy_revision>rev: raise ValueError('Future policy')
        current=db.execute('SELECT version FROM feed_configuration_versions WHERE feed_id=?',(result.feed_id,)).fetchone()
        exists=db.execute('SELECT id FROM feeds WHERE id=?',(result.feed_id,)).fetchone()
        if exists and result.status=='accepted' and result.result_version>(current['version'] if current else 0): raise ValueError('Future source version')

@router.get('/settings')
def settings(response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'; return policy(session)
@router.put('/settings')
def update_settings(data: PolicyInput, session: Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE')); previous=policy(session)
    if previous['revision']!=data.expected_revision: raise HTTPException(409,'Nastavení se změnilo; načtěte je znovu.')
    if previous['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_feed_update_policy(id,revision,mode) VALUES(1,:rev,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:rev,mode=:mode'''),{'rev':previous['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response: Response, status: Literal['pending','accepted','rejected']='pending', limit: int=Query(default=100,ge=1,le=100),session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [view(item) for item in session.execute(text('SELECT * FROM agent_feed_update_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier: str, response: Response, session: Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.get('/sources/{feed_id}',response_model=Context)
def read_context(feed_id: str, response: Response,session: Session=Depends(session_for_request)):
    try: canonical_id(feed_id)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    response.headers['Cache-Control']='private, no-store';return context(feed_id,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier: str,session: Session=Depends(session_for_request)):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if not item: raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':result=view(item);session.commit();return result
    setting=policy(session)
    if item['status']!='pending' or setting['mode']!='review' or setting['revision']!=item['policy_revision']:
        raise HTTPException(409,'Žádost nebo režim se změnily; žádost nelze potvrdit.')
    apply(session,item);result=view(row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier: str,session: Session=Depends(session_for_request)):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if not item: raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted': raise HTTPException(409,'Žádost již byla provedena.')
    if item['status']=='pending': session.execute(text("UPDATE agent_feed_update_requests SET status='rejected',resolved_at=:time WHERE id=:id"),{'id':identifier,'time':now()})
    result=view(row(session,identifier));session.commit();return result
