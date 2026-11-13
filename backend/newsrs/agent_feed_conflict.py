"""User-reviewed, version-fenced agent decisions for ambiguous RSS observations."""
from hashlib import sha256
import json
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import select,text
from sqlalchemy.orm import Session
from newsrs import feed_conflicts
from newsrs.agent_feed_context import Snapshot as ConflictSnapshot, CandidateComparison
from newsrs.agent_feed_refresh import PolicyInput
from newsrs.agent_feed_update import now,version
from newsrs.alert_history import timestamp
from newsrs.article_revisions import latest_revision
from newsrs.feeds import session_for_request
from newsrs.models import ArticleDecision,Feed
from newsrs.music_styles import canonical_id

router=APIRouter(prefix='/api/v1/agent-feed-conflicts',tags=['agent-feed-conflicts'])
MAX_REQUESTS=10000
MAX_PENDING=100
HASH=r'^[0-9a-f]{64}$'
class Match(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    article_id:str
    revision_id:str
    decision_id:str|None
    _ids=field_validator('article_id','revision_id')(canonical_id)
    @field_validator('decision_id')
    @classmethod
    def valid_decision(cls,value):return canonical_id(value) if value is not None else None
class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    feed_id:str;conflict_id:str;feed_title:str;feed_url:str
    state:Literal['pending','skipped','assigned']
    last_seen:str
    snapshot:ConflictSnapshot
    matches:list[Match]
    creation_available:bool
    token:str=Field(pattern=HASH)
    _ids=field_validator('feed_id','conflict_id')(canonical_id)
class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    action:Literal['skip','reopen','assign','create']
    expected_token:str=Field(pattern=HASH)
    article_id:str|None=None
    expected_revision_id:str|None=None
    _id=field_validator('request_id')(canonical_id)
    @field_validator('article_id','expected_revision_id')
    @classmethod
    def optional_ids(cls,value):return canonical_id(value) if value is not None else None
    @model_validator(mode='after')
    def coherent(self):
        if (self.article_id is not None)!=(self.action=='assign') or (self.expected_revision_id is not None)!=(self.action=='assign'):raise ValueError('Invalid assignment')
        return self
class Result(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    state:Literal['pending','skipped','assigned']
    last_refresh_conflicts:int|None=Field(ge=0)
    article_id:str|None=None
    revision_id:str|None=None
    _id=field_validator('id')(canonical_id)
    @field_validator('article_id','revision_id')
    @classmethod
    def optional_ids(cls,value):return canonical_id(value) if value is not None else None
    @model_validator(mode='after')
    def coherent(self):
        if (self.article_id is not None)!=(self.state=='assigned') or (self.revision_id is not None)!=(self.state=='assigned'):raise ValueError('Invalid result')
        return self
class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str;feed_id:str;conflict_id:str
    action:Literal['skip','reopen','assign','create']
    expected_token:str=Field(pattern=HASH)
    article_id:str|None
    expected_revision_id:str|None
    context:Context
    comparison:CandidateComparison|None
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','accepted','rejected']
    result:Result|None
    created_at:str;resolved_at:str|None
    _ids=field_validator('id','feed_id','conflict_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        Proposal(request_id=self.id,action=self.action,expected_token=self.expected_token,article_id=self.article_id,expected_revision_id=self.expected_revision_id)
        if self.context.feed_id!=self.feed_id or self.context.conflict_id!=self.conflict_id or self.context.token!=self.expected_token:raise ValueError('Mismatched context')
        if (self.comparison is not None)!=(self.action=='assign'):raise ValueError('Mismatched comparison')
        if self.comparison and (self.comparison.captured.id!=self.expected_revision_id or not self.comparison.assignment_proposal.available):raise ValueError('Invalid comparison')
        if timestamp(self.created_at)!=self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at)!=self.resolved_at):raise ValueError('Invalid time')
        if (self.resolved_at is None)!=(self.status=='pending') or (self.result is not None)!=(self.status=='accepted'):raise ValueError('Invalid resolution')
        if self.result and (self.result.id!=self.conflict_id or self.result.state!={'skip':'skipped','reopen':'pending','assign':'assigned','create':'assigned'}[self.action] or (self.action=='assign' and self.result.article_id!=self.article_id)):raise ValueError('Invalid result')
        return self

def encode(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def policy(session):
    item=session.execute(text('SELECT revision,mode FROM agent_feed_conflict_policy WHERE id=1')).mappings().one_or_none()
    return dict(item) if item else {'revision':0,'mode':'review'}
def row(session,identifier):return session.execute(text('SELECT * FROM agent_feed_conflict_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def view(item):
    value=dict(item);raw=value.pop('context_json');bundle=json.loads(raw)
    if bundle['comparison'] is not None:bundle['comparison']=CandidateComparison.model_validate_json(encode(bundle['comparison']))
    value.update(bundle)
    result=value.pop('result_json');value['result']=json.loads(result) if result is not None else None
    parsed=Review.model_validate(value)
    if encode({'context':parsed.context.model_dump(mode='json'),'comparison':parsed.comparison.model_dump(mode='json') if parsed.comparison else None})!=raw or (result is not None and encode(parsed.result.model_dump(mode='json'))!=result):raise ValueError('Invalid encoding')
    return parsed
def lookup(identifier,session):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    item=row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    return view(item)
def context(feed_id,conflict_id,session):
    feed=session.get(Feed,feed_id)
    item=session.execute(text('SELECT snapshot,fingerprint,last_seen,ignored_at,active_assignment_id FROM feed_conflict_records WHERE feed_id=:feed AND id=:id'),{'feed':feed_id,'id':conflict_id}).mappings().one_or_none()
    if feed is None or item is None:raise HTTPException(404,'Sporná položka nebyla nalezena.')
    source=json.loads(item['snapshot']);matched=feed_conflicts._matching_articles(session,feed_id,source['item']);matches=[]
    for article in sorted(matched,key=lambda a:a.id):
        revision=latest_revision(session,article.id)
        if revision is None:raise HTTPException(409,'Znění zprávy není dostupné.')
        decision=session.scalar(select(ArticleDecision).where(ArticleDecision.article_id==article.id).order_by(ArticleDecision.sequence.desc()).limit(1))
        matches.append(Match(article_id=article.id,revision_id=revision.id,decision_id=decision.id if decision else None))
    state='assigned' if item['active_assignment_id'] else 'skipped' if item['ignored_at'] else 'pending'
    history=session.execute(text('SELECT (SELECT count(*) FROM feed_conflict_decisions WHERE conflict_id=:id)+(SELECT count(*) FROM feed_conflict_assignments WHERE conflict_id=:id)'),{'id':conflict_id}).scalar_one()
    material={'feed_id':feed_id,'conflict_id':conflict_id,'source_created':feed.created_at.isoformat(),'source_version':version(session,feed_id),
        'refresh_batch':feed.last_refresh_batch.isoformat() if feed.last_refresh_batch else None,'fingerprint':item['fingerprint'],
        'last_seen':item['last_seen'],'ignored_at':item['ignored_at'],'assignment':item['active_assignment_id'],'history':history,
        'matches':[m.model_dump() for m in matches]}
    token=sha256(encode(material).encode()).hexdigest()
    return Context(feed_id=feed_id,conflict_id=conflict_id,feed_title=feed.title,feed_url=feed.url,state=state,
        last_seen=item['last_seen'],snapshot=ConflictSnapshot.model_validate(source),matches=matches,
        creation_available=bool(state=='pending' and not source['candidates'] and not matches and feed.last_refresh_batch and item['last_seen']==feed_conflicts.time_text(feed.last_refresh_batch)),token=token)
def validate_action(ctx,data,session):
    if data.action in ('skip','assign','create') and ctx.state!='pending':raise HTTPException(409,'Položka již není k prověření.')
    if data.action=='reopen' and ctx.state not in ('skipped','assigned'):raise HTTPException(409,'Položka již čeká na prověření.')
    if data.action=='create' and not ctx.creation_available:raise HTTPException(409,'Novou zprávu z položky již nelze vytvořit.')
    if data.action=='assign':
        value=CandidateComparison.model_validate(feed_conflicts.conflict_candidate_locked(ctx.feed_id,ctx.conflict_id,data.article_id,session))
        if value.captured.id!=data.expected_revision_id or not value.assignment_proposal.available:raise HTTPException(409,'Zvolený podklad se změnil nebo jej nelze přiřadit.')
        return value
    return None

def apply(session,item):
    request=view(item);ctx=context(item['feed_id'],item['conflict_id'],session)
    if ctx.token!=item['expected_token']:raise HTTPException(409,'Položka nebo její podklady se změnily; načtěte je znovu.')
    data=Proposal(request_id=request.id,action=request.action,expected_token=request.expected_token,article_id=request.article_id,expected_revision_id=request.expected_revision_id)
    validate_action(ctx,data,session)
    if data.action in ('skip','reopen'):
        result=feed_conflicts.decide_conflict_locked(ctx.feed_id,ctx.conflict_id,feed_conflicts.ConflictDecision(action=data.action,expected_state=ctx.state),session)
    elif data.action=='assign':
        result=feed_conflicts.assign_conflict_locked(ctx.feed_id,ctx.conflict_id,feed_conflicts.AssignmentInput(article_id=data.article_id,expected_revision_id=data.expected_revision_id),session)
    else:result=feed_conflicts.create_article_locked(ctx.feed_id,ctx.conflict_id,session)
    parsed=Result.model_validate(result)
    session.execute(text("UPDATE agent_feed_conflict_requests SET status='accepted',result_json=:result,resolved_at=:stamp WHERE id=:id AND status='pending'"),{'result':encode(parsed.model_dump(mode='json')),'stamp':now(),'id':request.id})
def submit(feed_id,conflict_id,data,session):
    session.execute(text('BEGIN IMMEDIATE'));old=row(session,data.request_id)
    if old:
        if tuple(old[k] for k in ('feed_id','conflict_id','action','expected_token','article_id','expected_revision_id'))!=(feed_id,conflict_id,data.action,data.expected_token,data.article_id,data.expected_revision_id):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=view(old);session.commit();return result
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_feed_conflict_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    ctx=context(feed_id,conflict_id,session)
    if ctx.token!=data.expected_token:raise HTTPException(409,'Položka nebo její podklady se změnily; načtěte je znovu.')
    comparison=validate_action(ctx,data,session);setting=policy(session)
    payload=encode({'context':ctx.model_dump(mode='json'),'comparison':comparison.model_dump(mode='json') if comparison else None})
    session.execute(text("""INSERT INTO agent_feed_conflict_requests(id,feed_id,conflict_id,action,expected_token,article_id,expected_revision_id,context_json,policy_revision,status,created_at)
        VALUES(:id,:feed,:conflict,:action,:token,:article,:revision,:context,:policy,'pending',:created)"""),{'id':data.request_id,'feed':feed_id,'conflict':conflict_id,'action':data.action,'token':data.expected_token,'article':data.article_id,'revision':data.expected_revision_id,'context':payload,'policy':setting['revision'],'created':now()})
    if setting['mode']=='direct':apply(session,row(session,data.request_id))
    result=view(row(session,data.request_id));session.commit();return result

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_feed_conflict_policy LIMIT 2').fetchall();requests=db.execute('SELECT * FROM agent_feed_conflict_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS:raise ValueError('Too many requests')
    revision=0
    if settings:
        item=dict(settings[0]);revision=item['revision']
        if item['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or item['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    pending=0
    for item in requests:
        value=view(item)
        if value.policy_revision>revision:raise ValueError('Future policy')
        conflict=db.execute('SELECT feed_id,snapshot FROM feed_conflict_records WHERE id=?',(value.conflict_id,)).fetchone()
        if not conflict or conflict['feed_id']!=value.feed_id or ConflictSnapshot.model_validate(json.loads(conflict['snapshot']))!=value.context.snapshot:raise ValueError('Missing or mismatched conflict')
        if value.result and value.result.state=='assigned':
            assignment=db.execute('SELECT 1 FROM feed_conflict_assignments WHERE conflict_id=? AND article_id=? AND result_revision_id=?',(value.conflict_id,value.result.article_id,value.result.revision_id)).fetchone()
            if not assignment:raise ValueError('Missing assignment')
        pending+=int(value.status=='pending')
    if pending>MAX_PENDING:raise ValueError('Too many pending requests')

@router.get('/settings')
def settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def set_policy(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Nastavení se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_feed_conflict_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/context/{feed_id}/{conflict_id}',response_model=Context)
def read_context(feed_id:str,conflict_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN'));return context(feed_id,conflict_id,session)
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','accepted','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [view(item) for item in session.execute(text('SELECT * FROM agent_feed_conflict_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':result=view(item);session.commit();return result
    setting=policy(session)
    if item['status']!='pending' or setting['mode']!='review' or setting['revision']!=item['policy_revision']:raise HTTPException(409,'Žádost nebo režim se změnily.')
    apply(session,item);result=view(row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));item=row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='accepted':raise HTTPException(409,'Žádost již byla provedena.')
    if item['status']=='pending':session.execute(text("UPDATE agent_feed_conflict_requests SET status='rejected',resolved_at=:stamp WHERE id=:id"),{'id':identifier,'stamp':now()})
    result=view(row(session,identifier));session.commit();return result
