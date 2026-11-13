"""Versioned, reviewable agent changes to automatic feed selection rules."""
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.agent_feed_update import check, now
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id
from newsrs.selection_rules import SelectionRuleInput, put_rule_locked
from newsrs.selection_rule_schema import clean_terms, decode_terms, encode_terms

router=APIRouter(prefix='/api/v1/agent-feed-rules',tags=['agent-feed-rules'])
MAX_REQUESTS=100000
MAX_PENDING=100
class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['direct','review']
    expected_revision:int=Field(ge=0,lt=2147483647)
class Values(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    enabled:bool
    terms:list[str]=Field(max_length=10)
    max_age_hours:int|None=Field(ge=1,le=720)
    _terms=field_validator('terms')(clean_terms)
class Proposal(Values):
    request_id:str
    expected_version:int=Field(ge=0,le=2147483647)
    expected_rule_revision:int=Field(ge=0,lt=2147483647)
    _id=field_validator('request_id')(canonical_id)
class Review(Values):
    id:str
    feed_id:str
    expected_version:int=Field(ge=0,le=2147483647)
    expected_rule_revision:int=Field(ge=0,lt=2147483647)
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','accepted','rejected']
    result_revision:int|None=Field(ge=0,le=2147483647)
    created_at:str
    resolved_at:str|None
    _ids=field_validator('id','feed_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if timestamp(self.created_at)!=self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at)!=self.resolved_at):raise ValueError('Invalid timestamp')
        if self.status=='pending' and (self.result_revision is not None or self.resolved_at is not None):raise ValueError('Invalid pending')
        if self.status=='rejected' and (self.result_revision is not None or self.resolved_at is None):raise ValueError('Invalid rejected')
        if self.status=='accepted' and (self.result_revision not in (self.expected_rule_revision,self.expected_rule_revision+1) or self.resolved_at is None or (self.expected_rule_revision==0 and self.result_revision!=1)):raise ValueError('Invalid accepted')
        return self

def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_feed_rule_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'review'}
def row(session,identifier):return session.execute(text('SELECT * FROM agent_feed_rule_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def view(value):
    item=dict(value)
    if type(item['enabled']) is not int or item['enabled'] not in (0,1):raise ValueError('Invalid enabled')
    item['enabled']=bool(item['enabled']);item['terms']=decode_terms(item.pop('terms_json'))
    return Review.model_validate(item)
def lookup(identifier,session):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    item=row(session,identifier)
    if not item:raise HTTPException(404,'Žádost nebyla nalezena.')
    return view(item)
def apply(session,item):
    check(session,item['feed_id'],item['expected_version'],item['expected_rule_revision'])
    values=SelectionRuleInput(enabled=bool(item['enabled']),terms=decode_terms(item['terms_json']),max_age_hours=item['max_age_hours'],expected_revision=item['expected_rule_revision'])
    rule=put_rule_locked(item['feed_id'],values,session)
    session.execute(text("UPDATE agent_feed_rule_requests SET status='accepted',result_revision=:revision,resolved_at=:time WHERE id=:id AND status='pending'"),{'revision':rule.revision,'time':now(),'id':item['id']})
def submit(feed_id:str,data:Proposal,session:Session):
    session.execute(text('BEGIN IMMEDIATE'));previous=row(session,data.request_id)
    encoded=encode_terms(data.terms)
    if previous:
        wanted=(feed_id,data.expected_version,data.expected_rule_revision,int(data.enabled),encoded,data.max_age_hours)
        stored=tuple(previous[k] for k in ('feed_id','expected_version','expected_rule_revision','enabled','terms_json','max_age_hours'))
        if wanted!=stored:raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=view(previous);session.commit();return result
    check(session,feed_id,data.expected_version,data.expected_rule_revision)
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_feed_rule_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    setting=policy(session)
    session.execute(text('''INSERT INTO agent_feed_rule_requests(id,feed_id,expected_version,expected_rule_revision,enabled,terms_json,max_age_hours,policy_revision,status,created_at)
        VALUES(:id,:feed,:version,:rule,:enabled,:terms,:age,:policy,'pending',:created)'''),
        {'id':data.request_id,'feed':feed_id,'version':data.expected_version,'rule':data.expected_rule_revision,'enabled':int(data.enabled),
         'terms':encoded,'age':data.max_age_hours,'policy':setting['revision'],'created':now()})
    if setting['mode']=='direct':apply(session,row(session,data.request_id))
    result=view(row(session,data.request_id));session.commit();return result

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_feed_rule_policy LIMIT 2').fetchall()
    requests=db.execute('SELECT * FROM agent_feed_rule_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS:raise ValueError('Too many requests')
    revision=0
    if settings:
        item=dict(settings[0]);revision=item['revision']
        if item['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or item['mode'] not in ('direct','review'):raise ValueError('Invalid policy')
    for item in requests:
        result=view(item)
        if result.policy_revision>revision:raise ValueError('Future policy')
        current=db.execute('SELECT revision,enabled,terms_json,max_age_hours FROM feed_selection_rules WHERE feed_id=?',(result.feed_id,)).fetchone()
        exists=db.execute('SELECT id FROM feeds WHERE id=?',(result.feed_id,)).fetchone()
        if exists and result.status=='accepted' and result.result_revision>(current['revision'] if current else 0):raise ValueError('Future rule')
        if exists and current and result.status=='accepted' and result.result_revision==current['revision'] and (int(result.enabled),encode_terms(result.terms),result.max_age_hours)!=(current['enabled'],current['terms_json'],current['max_age_hours']):raise ValueError('Mismatched current rule')

@router.get('/settings')
def settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def set_policy(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Nastavení se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_feed_rule_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','accepted','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [view(item) for item in session.execute(text('SELECT * FROM agent_feed_rule_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if not item:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':result=view(item);session.commit();return result
    setting=policy(session)
    if item['status']!='pending' or setting['mode']!='review' or setting['revision']!=item['policy_revision']:raise HTTPException(409,'Žádost nebo režim se změnily.')
    apply(session,item);result=view(row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if not item:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':raise HTTPException(409,'Žádost již byla provedena.')
    if item['status']=='pending':session.execute(text("UPDATE agent_feed_rule_requests SET status='rejected',resolved_at=:time WHERE id=:id"),{'id':identifier,'time':now()})
    result=view(row(session,identifier));session.commit();return result
