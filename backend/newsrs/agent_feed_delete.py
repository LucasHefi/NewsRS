"""Version-fenced source deletion with separate consent and durable receipts."""
import json
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from newsrs.agent_feed_update import check, now
from newsrs.agent_feed_refresh import Snapshot as RefreshSnapshot, Proposal, PolicyInput
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.models import FeedSelectionRule, utc_now
from newsrs.music_styles import canonical_id
from newsrs.selection_rules import view as rule_view

router=APIRouter(prefix='/api/v1/agent-feed-deletes',tags=['agent-feed-deletes'])
MAX_REQUESTS=100000
MAX_PENDING=100

class Snapshot(RefreshSnapshot):
    source_created_at:str
    @field_validator('source_created_at')
    @classmethod
    def valid_time(cls,value):
        if timestamp(value)!=value: raise ValueError('Invalid source creation time')
        return value

class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    feed_id:str
    expected_version:int=Field(ge=0,le=2147483647)
    expected_rule_revision:int=Field(ge=0,le=2147483647)
    snapshot:Snapshot
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','accepted','rejected']
    created_at:str
    resolved_at:str|None
    _ids=field_validator('id','feed_id')(canonical_id)
    @model_validator(mode='after')
    def valid_state(self):
        if timestamp(self.created_at)!=self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at)!=self.resolved_at): raise ValueError('Invalid time')
        if (self.resolved_at is None)!=(self.status=='pending'): raise ValueError('Invalid resolution')
        return self

def policy(session):
    item=session.execute(text('SELECT revision,mode FROM agent_feed_delete_policy WHERE id=1')).mappings().one_or_none()
    return dict(item) if item else {'revision':0,'mode':'review'}
def row(session,identifier):
    return session.execute(text('SELECT * FROM agent_feed_delete_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def view(item):
    value=dict(item);raw=value.pop('snapshot_json');value['snapshot']=json.loads(raw)
    result=Review.model_validate(value)
    if encode(result.snapshot)!=raw: raise ValueError('Invalid snapshot encoding')
    return result
def encode(snapshot):
    return json.dumps(snapshot.model_dump(),ensure_ascii=False,sort_keys=True,separators=(',',':'))
def capture(session,feed):
    rule=rule_view(session.get(FeedSelectionRule,feed.id))
    return Snapshot(title=feed.title,url=feed.url,enabled=feed.enabled,rule_enabled=rule.enabled,rule_terms=rule.terms,rule_max_age_hours=rule.max_age_hours,source_created_at=timestamp(feed.created_at.isoformat()))
def lookup(identifier,session):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    item=row(session,identifier)
    if item is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    return view(item)
def apply(session,item):
    feed=check(session,item['feed_id'],item['expected_version'],item['expected_rule_revision'])
    if encode(capture(session,feed))!=item['snapshot_json']: raise HTTPException(409,'Zdroj se změnil; načtěte jej znovu.')
    if feed.refresh_lease_until is not None and feed.refresh_lease_until>utc_now(): raise HTTPException(409,'Zdroj se právě načítá; zkuste to později.')
    session.delete(feed)
    try: session.flush()
    except IntegrityError as exc: raise HTTPException(409,'Zdroj obsahuje zprávy nebo sporné položky a nelze jej odstranit.') from exc
    session.execute(text("UPDATE agent_feed_delete_requests SET status='accepted',resolved_at=:time WHERE id=:id AND status='pending'"),{'time':now(),'id':item['id']})
def submit(feed_id,data,session):
    session.execute(text('BEGIN IMMEDIATE'));old=row(session,data.request_id)
    if old:
        if (old['feed_id'],old['expected_version'],old['expected_rule_revision'])!=(feed_id,data.expected_version,data.expected_rule_revision): raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=view(old);session.commit();return result
    feed=check(session,feed_id,data.expected_version,data.expected_rule_revision)
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_feed_delete_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING: raise HTTPException(409,'Seznam žádostí je plný.')
    setting=policy(session)
    session.execute(text("""INSERT INTO agent_feed_delete_requests(id,feed_id,expected_version,expected_rule_revision,snapshot_json,policy_revision,status,created_at)
        VALUES(:id,:feed,:version,:rule,:snapshot,:policy,'pending',:created)"""),{'id':data.request_id,'feed':feed_id,'version':data.expected_version,'rule':data.expected_rule_revision,'snapshot':encode(capture(session,feed)),'policy':setting['revision'],'created':now()})
    if setting['mode']=='direct': apply(session,row(session,data.request_id))
    result=view(row(session,data.request_id));session.commit();return result

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_feed_delete_policy LIMIT 2').fetchall()
    requests=db.execute('SELECT * FROM agent_feed_delete_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS: raise ValueError('Too many requests')
    revision=0
    if settings:
        item=dict(settings[0]);revision=item['revision']
        if item['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or item['mode'] not in ('direct','review'): raise ValueError('Invalid policy')
    pending=0
    for item in requests:
        parsed=view(item)
        if parsed.policy_revision>revision: raise ValueError('Future policy')
        pending+=int(parsed.status=='pending')
    if pending>MAX_PENDING: raise ValueError('Too many pending requests')

@router.get('/settings')
def settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def set_policy(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision: raise HTTPException(409,'Nastavení se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_feed_delete_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','accepted','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [view(item) for item in session.execute(text('SELECT * FROM agent_feed_delete_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if not item: raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted': result=view(item);session.commit();return result
    setting=policy(session)
    if item['status']!='pending' or setting['mode']!='review' or setting['revision']!=item['policy_revision']: raise HTTPException(409,'Žádost nebo režim se změnily.')
    apply(session,item);result=view(row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if not item: raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted': raise HTTPException(409,'Žádost již byla provedena.')
    if item['status']=='pending': session.execute(text("UPDATE agent_feed_delete_requests SET status='rejected',resolved_at=:time WHERE id=:id"),{'id':identifier,'time':now()})
    result=view(row(session,identifier));session.commit();return result
