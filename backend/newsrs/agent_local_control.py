"""One-shot agent commands for the lease-holding local player only."""
from hashlib import sha256
from hmac import compare_digest
import secrets,time
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.agent_feed_refresh import PolicyInput
from newsrs.feeds import session_for_request
from newsrs.models import PlaylistRules
from newsrs.music_styles import canonical_id
from newsrs.playback_lease import TOKEN,local_status_locked
from newsrs.playlist import _state

router=APIRouter(prefix='/api/v1/agent-local-control',tags=['agent-local-control'])
TTL=300
UNCERTAIN=30
MAX_REQUESTS=10000
MAX_OPEN=50
class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    action:Literal['pause','resume','stop','next','previous','seek']
    player_id:str
    entry_id:str
    phase:Literal['playing','paused']
    transition:int=Field(ge=0,le=2147483647)
    playlist_revision:int=Field(ge=0,le=2147483647)
    rules_revision:int=Field(ge=0,le=2147483647)
    seek_seconds:float|None=Field(default=None,ge=0,le=604800,allow_inf_nan=False)
    _ids=field_validator('request_id','player_id','entry_id')(canonical_id)
    @model_validator(mode='after')
    def shape(self):
        if (self.seek_seconds is not None)!=(self.action=='seek'):raise ValueError('Neplatný posun.')
        if (self.action=='pause' and self.phase!='playing') or (self.action=='resume' and self.phase!='paused'):raise ValueError('Akce neodpovídá stavu.')
        return self
class Review(Proposal):
    title:str=Field(max_length=1000)
    source_title:str=Field(max_length=1000)
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','ready','delivered','completed','failed','rejected','expired','uncertain']
    created_at:float=Field(ge=0,allow_inf_nan=False)
    expires_at:float=Field(ge=0,allow_inf_nan=False)
    delivered_at:float|None=Field(ge=0,allow_inf_nan=False)
    resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    result_code:Literal['applied','changed','unavailable']|None
    @model_validator(mode='after')
    def consistent(self):
        if self.expires_at-self.created_at!=TTL or (self.delivered_at is not None and self.delivered_at<self.created_at) or (self.resolved_at is not None and self.resolved_at<self.created_at):raise ValueError('Invalid expiry')
        if (self.delivered_at is not None)!=(self.status in ('delivered','completed','failed','uncertain')):raise ValueError('Invalid delivery')
        if (self.resolved_at is not None)!=(self.status in ('completed','failed','rejected','expired','uncertain')):raise ValueError('Invalid resolution')
        if (self.result_code=='applied')!=(self.status=='completed') or (self.result_code in ('changed','unavailable'))!=(self.status=='failed'):raise ValueError('Invalid result')
        return self
class Ack(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    claim:str
    result:Literal['applied','changed','unavailable']
    @field_validator('claim')
    @classmethod
    def valid_claim(cls,value):
        if not TOKEN.fullmatch(value):raise ValueError('Invalid claim')
        return value

def policy(session):
    item=session.execute(text('SELECT revision,mode FROM agent_local_control_policy WHERE id=1')).mappings().one_or_none()
    return dict(item) if item else {'revision':0,'mode':'review'}
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_local_control_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    value=dict(row);value['request_id']=value.pop('id');value.pop('claim_hash')
    return Review.model_validate(value)
def _expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_local_control_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','ready') AND expires_at<=:now"),{'now':now})
    unknown=session.execute(text("UPDATE agent_local_control_requests SET status='uncertain',resolved_at=:now,claim_hash=NULL WHERE status='delivered' AND delivered_at<=:cutoff"),{'now':now,'cutoff':now-UNCERTAIN}).rowcount
    if unknown:
        # Later commands may have been prepared against a state changed by the
        # unacknowledged command. Require an explicit fresh request instead.
        session.execute(text("UPDATE agent_local_control_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','ready')"),{'now':now})
        session.execute(text("UPDATE agent_local_start_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','ready')"),{'now':now})
def _id(identifier):
    try:return canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
def context(session):
    sample=local_status_locked(session)['reported']
    if sample is None:raise HTTPException(409,'Místní přehrávač není dostupný nebo jeho stav zastaral.')
    rules=session.get(PlaylistRules,'main');return {**sample,'playlist_revision':_state(session).revision,'rules_revision':rules.revision if rules else 0}
def check(data,session):
    current=context(session)
    keys=('player_id','entry_id','phase','transition','playlist_revision','rules_revision')
    if any(getattr(data,k)!=current[k] for k in keys):raise HTTPException(409,'Přehrávač nebo playlist se změnil; načtěte stav znovu.')
    if data.action=='seek' and (current['duration_seconds'] is None or data.seek_seconds>current['duration_seconds']):raise HTTPException(409,'Délku nebo cílovou pozici nelze ověřit.')
    return current
def lookup(identifier,session):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(item);session.commit();return result
def submit(data,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);old=_row(session,data.request_id)
    keys=('action','player_id','entry_id','phase','transition','playlist_revision','rules_revision','seek_seconds')
    if old:
        if any(old[k]!=getattr(data,k) for k in keys):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','ready','delivered') THEN 1 ELSE 0 END) open FROM agent_local_control_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['open'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    current=check(data,session);setting=policy(session);stamp=time.time()
    args=data.model_dump();args.update(title=current['title'],source_title=current['source_title'],policy=setting['revision'],status='ready' if setting['mode']=='direct' else 'pending',created=stamp,expires=stamp+TTL)
    session.execute(text('''INSERT INTO agent_local_control_requests(id,action,player_id,entry_id,phase,transition,playlist_revision,rules_revision,seek_seconds,title,source_title,policy_revision,status,created_at,expires_at)
        VALUES(:request_id,:action,:player_id,:entry_id,:phase,:transition,:playlist_revision,:rules_revision,:seek_seconds,:title,:source_title,:policy,:status,:created,:expires)'''),args)
    result=_view(_row(session,data.request_id));session.commit();return result

def deliver(session,sample):
    """Called under the lease heartbeat transaction; a claimed command is never resent."""
    from newsrs.agent_local_start import _expire as expire_start
    expire_start(session);_expire(session);setting=policy(session)
    if session.execute(text("SELECT 1 FROM agent_local_control_requests WHERE status='delivered' UNION ALL SELECT 1 FROM agent_local_start_requests WHERE status='delivered' LIMIT 1")).first():return None
    requests=session.execute(text("SELECT * FROM agent_local_control_requests WHERE status='ready' AND player_id=:player ORDER BY created_at,id LIMIT 50"),{'player':sample.player_id}).mappings().all()
    for item in requests:
        request=_view(item)
        if item['policy_revision']!=setting['revision']:
            session.execute(text("UPDATE agent_local_control_requests SET status='expired',resolved_at=:now WHERE id=:id"),{'now':time.time(),'id':item['id']});continue
        try:check(request,session)
        except HTTPException:
            session.execute(text("UPDATE agent_local_control_requests SET status='expired',resolved_at=:now WHERE id=:id"),{'now':time.time(),'id':item['id']});continue
        claim=secrets.token_urlsafe(32);stamp=time.time()
        session.execute(text("UPDATE agent_local_control_requests SET status='delivered',delivered_at=:now,claim_hash=:hash WHERE id=:id AND status='ready'"),{'now':stamp,'hash':sha256(claim.encode('ascii')).hexdigest(),'id':item['id']})
        return {'request_id':item['id'],'claim':claim,'action':item['action'],'player_id':item['player_id'],'entry_id':item['entry_id'],'phase':item['phase'],'transition':item['transition'], 'playlist_revision':item['playlist_revision'],'rules_revision':item['rules_revision'],'seek_seconds':item['seek_seconds']}
    return None

def validate_backup(db):
    settings=db.execute('SELECT * FROM agent_local_control_policy LIMIT 2').fetchall();items=db.execute('SELECT * FROM agent_local_control_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(items)>MAX_REQUESTS:raise ValueError('Too many requests')
    revision=0
    if settings:
        p=dict(settings[0]);revision=p['revision']
        if p['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or p['mode'] not in ('direct','review'):raise ValueError('Invalid policy')
    for item in items:
        value=_view(item)
        if value.policy_revision>revision:raise ValueError('Future policy')
        if (item['claim_hash'] is not None)!=(value.status=='delivered') or (item['claim_hash'] is not None and (len(item['claim_hash'])!=64 or any(c not in '0123456789abcdef' for c in item['claim_hash']))):raise ValueError('Invalid claim')
    if sum(item['status'] in ('pending','ready','delivered') for item in items)>MAX_OPEN:raise ValueError('Too many open requests')

@router.get('/context')
def read_context(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN'));return context(session)
@router.get('/settings')
def settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)
@router.put('/settings')
def set_policy(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Nastavení se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:session.execute(text('''INSERT INTO agent_local_control_policy(id,revision,mode) VALUES(1,:revision,:mode)
        ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    if old['mode']!=data.mode:
        session.execute(text("UPDATE agent_local_control_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','ready')"),{'now':time.time()})
        session.execute(text("UPDATE agent_local_start_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','ready')"),{'now':time.time()})
    result=policy(session);session.commit();return result
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','ready','delivered','completed','failed','rejected','expired','uncertain']='pending',limit:int=Query(default=50,ge=1,le=50),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    result=[_view(item) for item in session.execute(text('SELECT * FROM agent_local_control_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()];session.commit();return result
@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='ready':result=_view(item);session.commit();return result
    setting=policy(session)
    if item['status']!='pending' or setting['mode']!='review' or setting['revision']!=item['policy_revision']:raise HTTPException(409,'Žádost nebo režim se změnily.')
    check(_view(item),session)
    session.execute(text("UPDATE agent_local_control_requests SET status='ready' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status'] not in ('pending','ready','rejected'):raise HTTPException(409,'Žádost již nelze zamítnout.')
    if item['status']!='rejected':session.execute(text("UPDATE agent_local_control_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/ack',response_model=Review)
def acknowledge(identifier:str,data:Ack,session:Session=Depends(session_for_request)):
    _id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']!='delivered' or not compare_digest(item['claim_hash'],sha256(data.claim.encode('ascii')).hexdigest()):raise HTTPException(409,'Příkaz již nelze potvrdit.')
    session.execute(text("UPDATE agent_local_control_requests SET status=:status,result_code=:code,resolved_at=:now,claim_hash=NULL WHERE id=:id"),{'status':'completed' if data.result=='applied' else 'failed','code':data.result,'now':time.time(),'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result
