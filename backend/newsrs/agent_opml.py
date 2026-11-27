"""Reviewable, idempotent OPML imports and consistency-fenced exports."""
import base64
from datetime import timedelta
from hashlib import sha256
import json
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from newsrs.agent_feed_refresh import PolicyInput
from newsrs.agent_feed_update import now
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request,validate_feed_title,validate_feed_url
from newsrs.models import Feed, utc_now
from newsrs.music_styles import canonical_id
from newsrs.opml_api import MAX_OPML_BYTES,MAX_SOURCES,parse_opml,export_opml

router=APIRouter(prefix='/api/v1/agent-opml',tags=['agent-opml'])
MAX_REQUESTS=10000
MAX_PENDING=20
MAX_EXPORT=16*1024*1024
CHUNK=256*1024
HASH=r'^[0-9a-f]{64}$'
class Input(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    content:str=Field(max_length=MAX_OPML_BYTES)
    @field_validator('content')
    @classmethod
    def valid_content(cls,value):
        parse_opml(value)
        return value
class Proposal(Input):
    request_id:str
    _id=field_validator('request_id')(canonical_id)
class Entry(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    title:str=Field(min_length=1,max_length=300)
    url:str=Field(min_length=1,max_length=2048)
    exists:bool
    _title=field_validator('title')(validate_feed_title)
    _url=field_validator('url')(validate_feed_url)
class Snapshot(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    entries:list[Entry]=Field(max_length=MAX_SOURCES)
    skipped:int=Field(ge=0,le=MAX_SOURCES)
    @model_validator(mode='after')
    def coherent(self):
        if len(self.entries)+self.skipped>MAX_SOURCES or len({e.url for e in self.entries})!=len(self.entries):raise ValueError('Invalid sources')
        return self
class Result(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    added:int=Field(ge=0,le=MAX_SOURCES)
    skipped:int=Field(ge=0,le=MAX_SOURCES)
    feed_ids:list[str]=Field(max_length=MAX_SOURCES)
    @model_validator(mode='after')
    def coherent(self):
        if len(self.feed_ids)!=self.added or len(set(self.feed_ids))!=self.added:raise ValueError('Invalid imported IDs')
        for identifier in self.feed_ids:canonical_id(identifier)
        return self
class Review(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    content_sha256:str=Field(pattern=HASH)
    snapshot:Snapshot
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','accepted','rejected']
    result:Result|None
    created_at:str
    resolved_at:str|None
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if timestamp(self.created_at)!=self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at)!=self.resolved_at):raise ValueError('Invalid time')
        if (self.resolved_at is None)!=(self.status=='pending') or (self.result is not None)!=(self.status=='accepted'):raise ValueError('Invalid resolution')
        if self.result and (self.result.added!=sum(not x.exists for x in self.snapshot.entries) or self.result.skipped!=self.snapshot.skipped+sum(x.exists for x in self.snapshot.entries)):raise ValueError('Invalid counts')
        return self
class ExportChunk(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    offset:int=Field(ge=0,le=MAX_EXPORT)
    total_bytes:int=Field(ge=0,le=MAX_EXPORT)
    sha256:str=Field(pattern=HASH)
    base64:str=Field(max_length=350000)
    next_offset:int|None=Field(ge=0,le=MAX_EXPORT)
    @model_validator(mode='after')
    def coherent(self):
        data=base64.b64decode(self.base64,validate=True);end=self.offset+len(data)
        if self.offset>self.total_bytes or len(data)!=min(CHUNK,self.total_bytes-self.offset) or self.next_offset!=(end if end<self.total_bytes else None):raise ValueError('Invalid export chunk')
        if self.offset==0 and end==self.total_bytes and sha256(data).hexdigest()!=self.sha256:raise ValueError('Invalid digest')
        return self

def encode(value):return json.dumps(value.model_dump(),ensure_ascii=False,sort_keys=True,separators=(',',':'))
def policy(session):
    value=session.execute(text('SELECT revision,mode FROM agent_opml_policy WHERE id=1')).mappings().one_or_none()
    return dict(value) if value else {'revision':0,'mode':'review'}
def row(session,identifier):return session.execute(text('SELECT * FROM agent_opml_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def view(item):
    value=dict(item);snapshot=value.pop('snapshot_json');result=value.pop('result_json');value['snapshot']=json.loads(snapshot);value['result']=json.loads(result) if result is not None else None
    parsed=Review.model_validate(value)
    if encode(parsed.snapshot)!=snapshot or (result is not None and encode(parsed.result)!=result):raise ValueError('Invalid encoding')
    return parsed
def lookup(identifier,session):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    item=row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    return view(item)
def snapshot(content,session):
    feeds,skipped=parse_opml(content)
    existing=set(session.scalars(select(Feed.url)))
    return Snapshot(entries=[Entry(title=title,url=url,exists=url in existing) for title,url in feeds],skipped=skipped)
def preview(data,session):
    session.execute(text('BEGIN'))
    return snapshot(data.content,session)
def apply(session,item):
    request=view(item);existing=set(session.scalars(select(Feed.url)))
    if any((entry.url in existing)!=entry.exists for entry in request.snapshot.entries):raise HTTPException(409,'Seznam zdrojů se změnil; vyžádejte nový návrh.')
    created=[]
    next_refresh=utc_now()+timedelta(minutes=10)
    for entry in request.snapshot.entries:
        if not entry.exists:
            feed=Feed(title=entry.title,url=entry.url,enabled=True,refresh_interval_minutes=10,next_refresh_at=next_refresh);session.add(feed);session.flush();created.append(feed.id)
    result=Result(added=len(created),skipped=request.snapshot.skipped+sum(entry.exists for entry in request.snapshot.entries),feed_ids=created)
    session.execute(text("UPDATE agent_opml_requests SET status='accepted',result_json=:result,resolved_at=:stamp WHERE id=:id AND status='pending'"),{'result':encode(result),'stamp':now(),'id':item['id']})
def submit(data,session):
    digest=sha256(data.content.encode('utf-8')).hexdigest();session.execute(text('BEGIN IMMEDIATE'));old=row(session,data.request_id)
    if old:
        if old['content_sha256']!=digest:raise HTTPException(409,'Identifikátor již patří jinému importu.')
        result=view(old);session.commit();return result
    counts=session.execute(text("SELECT count(*) AS total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_opml_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    setting=policy(session);value=snapshot(data.content,session)
    session.execute(text("""INSERT INTO agent_opml_requests(id,content_sha256,snapshot_json,policy_revision,status,created_at)
        VALUES(:id,:digest,:snapshot,:policy,'pending',:created)"""),{'id':data.request_id,'digest':digest,'snapshot':encode(value),'policy':setting['revision'],'created':now()})
    if setting['mode']=='direct':apply(session,row(session,data.request_id))
    result=view(row(session,data.request_id));session.commit();return result

def export(offset,expected_hash,session):
    if offset and expected_hash is None:raise HTTPException(422,'Od další části uveďte otisk první části.')
    session.execute(text('BEGIN'));payload=export_opml(session).body
    if len(payload)>MAX_EXPORT:raise HTTPException(409,'Export je příliš velký.')
    digest=sha256(payload).hexdigest()
    if expected_hash is not None and expected_hash!=digest:raise HTTPException(409,'Seznam zdrojů se změnil. Začněte export znovu.')
    if offset>len(payload):raise HTTPException(416,'Posun je mimo export.')
    data=payload[offset:offset+CHUNK];end=offset+len(data)
    return ExportChunk(offset=offset,total_bytes=len(payload),sha256=digest,base64=base64.b64encode(data).decode('ascii'),next_offset=end if end<len(payload) else None)

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_opml_policy LIMIT 2').fetchall();requests=db.execute('SELECT * FROM agent_opml_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS:raise ValueError('Too many requests')
    revision=0
    if settings:
        item=dict(settings[0]);revision=item['revision']
        if item['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or item['mode'] not in ('review','direct'):raise ValueError('Invalid policy')
    pending=0
    for item in requests:
        value=view(item)
        if value.policy_revision>revision:raise ValueError('Future policy')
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
        session.execute(text('''INSERT INTO agent_opml_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','accepted','rejected']='pending',limit:int=Query(default=20,ge=1,le=20),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [view(item) for item in session.execute(text('SELECT * FROM agent_opml_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]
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
    if item['status']=='pending':session.execute(text("UPDATE agent_opml_requests SET status='rejected',resolved_at=:stamp WHERE id=:id"),{'id':identifier,'stamp':now()})
    result=view(row(session,identifier));session.commit();return result
