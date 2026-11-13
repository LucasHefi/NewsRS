"""User-reviewed, version-fenced and at-most-once RSS refresh requests."""
from datetime import datetime,timedelta,timezone
import json
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.agent_feed_update import check,now
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request,validate_feed_title,validate_feed_url
from newsrs.models import Feed,FeedSelectionRule,utc_now
from newsrs.music_styles import canonical_id
from newsrs.refresh import RefreshResult,refresh_feed_with_lease
from newsrs.selection_rules import view as rule_view
from newsrs.selection_rule_schema import clean_terms

router=APIRouter(prefix='/api/v1/agent-feed-refresh',tags=['agent-feed-refresh'])
MAX_REQUESTS=100000
MAX_OPEN=100
EXPIRY_SECONDS=900
LEASE_SECONDS=90
UNCERTAIN_SECONDS=120

class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['direct','review']
    expected_revision:int=Field(ge=0,lt=2147483647)
class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    expected_version:int=Field(ge=0,le=2147483647)
    expected_rule_revision:int=Field(ge=0,le=2147483647)
    _id=field_validator('request_id')(canonical_id)
class Snapshot(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    title:str=Field(min_length=1,max_length=300)
    url:str=Field(min_length=1,max_length=2048)
    enabled:bool
    rule_enabled:bool
    rule_terms:list[str]=Field(max_length=10)
    rule_max_age_hours:int|None=Field(ge=1,le=720)
    _title=field_validator('title')(validate_feed_title)
    _url=field_validator('url')(validate_feed_url)
    _terms=field_validator('rule_terms')(clean_terms)
class Counts(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    added:int=Field(ge=0,le=1000);auto_selected:int=Field(ge=0,le=1000);updated:int=Field(ge=0,le=1000)
    changed:int=Field(ge=0,le=1000);selections_stale:int=Field(ge=0,le=1000);conflicts:int=Field(ge=0,le=1000);unchanged:bool
    @model_validator(mode='after')
    def coherent(self):
        if self.auto_selected>self.added or self.changed>self.updated or self.selections_stale>self.changed:raise ValueError('Invalid result')
        if self.unchanged and any((self.added,self.auto_selected,self.updated,self.changed,self.selections_stale,self.conflicts)):raise ValueError('Invalid unchanged result')
        return self
class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str;feed_id:str
    expected_version:int=Field(ge=0,le=2147483647)
    expected_rule_revision:int=Field(ge=0,le=2147483647)
    snapshot:Snapshot
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','approved','rejected','expired','running','completed','failed','uncertain']
    result:Counts|None
    error_code:Literal['changed','fetch_failed']|None
    created_at:str;expires_at:str;started_at:str|None;resolved_at:str|None
    _ids=field_validator('id','feed_id')(canonical_id)
    @model_validator(mode='after')
    def valid_state(self):
        for value in (self.created_at,self.expires_at,self.started_at,self.resolved_at):
            if value is not None and timestamp(value)!=value:raise ValueError('Invalid time')
        a=datetime.fromisoformat(self.created_at.replace('Z','+00:00'));b=datetime.fromisoformat(self.expires_at.replace('Z','+00:00'))
        if (b-a).total_seconds()!=EXPIRY_SECONDS or not self.snapshot.enabled:raise ValueError('Invalid snapshot')
        if (self.started_at is not None)!=(self.status in ('running','completed','failed','uncertain')):raise ValueError('Invalid start')
        if (self.resolved_at is not None)!=(self.status in ('rejected','expired','completed','failed','uncertain')):raise ValueError('Invalid resolution')
        if (self.result is not None)!=(self.status=='completed') or (self.error_code is not None)!=(self.status=='failed'):raise ValueError('Invalid result')
        return self

def policy(session):
    item=session.execute(text('SELECT revision,mode FROM agent_feed_refresh_policy WHERE id=1')).mappings().one_or_none()
    return dict(item) if item else {'revision':0,'mode':'review'}
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_feed_refresh_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    value=dict(row);raw=value.pop('snapshot_json');value['snapshot']=json.loads(raw);result=value.pop('result_json');value['result']=json.loads(result) if result else None
    parsed=Review.model_validate(value)
    if json.dumps(parsed.snapshot.model_dump(),ensure_ascii=False,sort_keys=True,separators=(',',':'))!=raw:raise ValueError('Invalid snapshot encoding')
    if result is not None and json.dumps(parsed.result.model_dump(),sort_keys=True,separators=(',',':'))!=result:raise ValueError('Invalid result encoding')
    return parsed

def _expire(session):
    current=datetime.now(timezone.utc);stamp=timestamp(current.isoformat())
    session.execute(text("UPDATE agent_feed_refresh_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','approved') AND expires_at<=:now"),{'now':stamp})
    session.execute(text("UPDATE agent_feed_refresh_requests SET status='uncertain',resolved_at=:now WHERE status='running' AND started_at<=:cutoff"),{'now':stamp,'cutoff':timestamp((current-timedelta(seconds=UNCERTAIN_SECONDS)).isoformat())})
def _id(value):
    try:return canonical_id(value)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None

def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(item);session.commit();return result

def submit(feed_id,data,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=_row(session,data.request_id)
    if old:
        if (old['feed_id'],old['expected_version'],old['expected_rule_revision'])!=(feed_id,data.expected_version,data.expected_rule_revision):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    feed=check(session,feed_id,data.expected_version,data.expected_rule_revision)
    if not feed.enabled:raise HTTPException(409,'Pozastavený zdroj nelze načíst.')
    rule=rule_view(session.get(FeedSelectionRule,feed_id))
    snapshot=Snapshot(title=feed.title,url=feed.url,enabled=feed.enabled,rule_enabled=rule.enabled,rule_terms=rule.terms,rule_max_age_hours=rule.max_age_hours)
    setting=policy(session)
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status IN ('pending','approved','running') THEN 1 ELSE 0 END) AS open FROM agent_feed_refresh_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['open'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    current=datetime.now(timezone.utc)
    session.execute(text('''INSERT INTO agent_feed_refresh_requests(id,feed_id,expected_version,expected_rule_revision,snapshot_json,policy_revision,status,created_at,expires_at)
        VALUES(:id,:feed,:version,:rule,:snapshot,:policy,:status,:created,:expires)'''),
        {'id':data.request_id,'feed':feed_id,'version':data.expected_version,'rule':data.expected_rule_revision,
         'snapshot':json.dumps(snapshot.model_dump(),ensure_ascii=False,sort_keys=True,separators=(',',':')),'policy':setting['revision'],
         'status':'pending' if setting['mode']=='review' else 'approved','created':timestamp(current.isoformat()),
         'expires':timestamp((current+timedelta(seconds=EXPIRY_SECONDS)).isoformat())})
    result=_view(_row(session,data.request_id));session.commit();return result

def claim(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status'] in ('running','completed','failed','uncertain'):
        result=_view(item);session.commit();return result,False
    setting=policy(session)
    if item['status']!='approved' or setting['revision']!=item['policy_revision'] or item['expires_at']<=now():raise HTTPException(409,'Žádost není schválená, vypršela nebo se změnilo nastavení.')
    feed=check(session,item['feed_id'],item['expected_version'],item['expected_rule_revision'])
    current=utc_now()
    if not feed.enabled:raise HTTPException(409,'Pozastavený zdroj nelze načíst.')
    if feed.refresh_lease_until is not None and feed.refresh_lease_until>current:raise HTTPException(409,'Zdroj se právě načítá.')
    feed.refresh_lease_token=identifier;feed.refresh_lease_until=current+timedelta(seconds=LEASE_SECONDS)
    session.execute(text("UPDATE agent_feed_refresh_requests SET status='running',started_at=:time WHERE id=:id"),{'id':identifier,'time':now()})
    session.flush();result=_view(_row(session,identifier));session.commit();return result,True

def execute(identifier,session):
    item=_row(session,identifier)
    if item is None or item['status']!='running':raise HTTPException(409,'Žádost již není spuštěna.')
    feed_id=item['feed_id'];expected=item['expected_version'];rule_rev=item['expected_rule_revision'];policy_rev=item['policy_revision']
    session.rollback()
    def guard(s):
        request=_row(s,identifier)
        if not request or request['status']!='running' or policy(s)['revision']!=policy_rev:raise HTTPException(409,'Žádost nebo režim se během načítání změnily.')
        check(s,feed_id,expected,rule_rev)
    def finish(s,result:RefreshResult):
        counts=Counts.model_validate(result.model_dump())
        feed=s.get(Feed,feed_id)
        if feed is None or feed.refresh_lease_token!=identifier:raise HTTPException(409,'Načítání převzal jiný proces.')
        feed.refresh_lease_token=feed.refresh_lease_until=None
        encoded=json.dumps(counts.model_dump(),sort_keys=True,separators=(',',':'))
        s.execute(text("UPDATE agent_feed_refresh_requests SET status='completed',result_json=:result,resolved_at=:time WHERE id=:id AND status='running'"),{'id':identifier,'result':encoded,'time':now()})
    try:
        refresh_feed_with_lease(feed_id,session,identifier,pre_fetch=guard,pre_apply=guard,before_commit=finish)
    except HTTPException as exc:
        session.rollback();_finish_failure(identifier,session,'fetch_failed' if exc.status_code==502 else 'changed')
    except Exception:
        session.rollback();_finish_failure(identifier,session,None)
    return lookup(identifier,session)

def _finish_failure(identifier,session,code):
    session.execute(text('BEGIN IMMEDIATE'));item=_row(session,identifier)
    if item and item['status']=='running':
        session.execute(text("UPDATE agent_feed_refresh_requests SET status=:status,error_code=:code,resolved_at=:time WHERE id=:id AND status='running'"),{'id':identifier,'status':'failed' if code else 'uncertain','code':code,'time':now()})
        feed=session.get(Feed,item['feed_id'])
        if feed and feed.refresh_lease_token==identifier:feed.refresh_lease_token=feed.refresh_lease_until=None
    session.commit()

def validate_backup(db):
    policies=db.execute('SELECT * FROM agent_feed_refresh_policy LIMIT 2').fetchall();rows=db.execute('SELECT * FROM agent_feed_refresh_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(policies)>1 or len(rows)>MAX_REQUESTS:raise ValueError('Too many requests')
    revision=0
    if policies:
        p=dict(policies[0]);revision=p['revision']
        if p['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or p['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    if sum(x['status'] in ('pending','approved','running') for x in rows)>MAX_OPEN:raise ValueError('Too many open requests')
    for row in rows:
        item=_view(row)
        if item.policy_revision>revision:raise ValueError('Invalid policy revision')

@router.get('/settings')
def settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def set_policy(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Nastavení se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:session.execute(text('''INSERT INTO agent_feed_refresh_policy(id,revision,mode) VALUES(1,:revision,:mode)
        ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','approved','rejected','expired','running','completed','failed','uncertain']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    result=[_view(item) for item in session.execute(text('SELECT * FROM agent_feed_refresh_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()];session.commit();return result
@router.get('/requests/{identifier}',response_model=Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='approved':result=_view(item);session.commit();return result
    setting=policy(session)
    if item['status']!='pending' or setting['mode']!='review' or item['policy_revision']!=setting['revision']:raise HTTPException(409,'Žádost vypršela nebo se změnil režim.')
    check(session,item['feed_id'],item['expected_version'],item['expected_rule_revision'])
    session.execute(text("UPDATE agent_feed_refresh_requests SET status='approved' WHERE id=:id"),{'id':identifier});result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status'] not in ('pending','approved','rejected'):raise HTTPException(409,'Žádost již nelze zamítnout.')
    if item['status']!='rejected':session.execute(text("UPDATE agent_feed_refresh_requests SET status='rejected',resolved_at=:time WHERE id=:id"),{'id':identifier,'time':now()})
    result=_view(_row(session,identifier));session.commit();return result
