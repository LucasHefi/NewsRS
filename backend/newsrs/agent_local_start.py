"""User-reviewed, one-shot startup of a registered idle local player."""
from hashlib import sha256
from hmac import compare_digest
import secrets,time
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs import agent_local_control as control
from newsrs.feeds import session_for_request
from newsrs.models import PlaylistRules
from newsrs.music_styles import canonical_id
from newsrs.playback_lease import TOKEN,_lease
from newsrs.playlist import _state,_view as playlist_view

router=APIRouter(prefix='/api/v1/agent-local-start',tags=['agent-local-start'])
PRESENCE_TTL=9
MAX_REQUESTS=10000
MAX_OPEN=50
class Presence(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    player_id:str
    secret:str
    transition:int=Field(ge=0,le=2147483647)
    _id=field_validator('player_id')(canonical_id)
    @field_validator('secret')
    @classmethod
    def valid_secret(cls,value):
        if not TOKEN.fullmatch(value):raise ValueError('Neplatná relace.')
        return value
class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str;player_id:str;entry_id:str
    transition:int=Field(ge=0,le=2147483647)
    playlist_revision:int=Field(ge=0,le=2147483647)
    rules_revision:int=Field(ge=0,le=2147483647)
    lease_epoch:int=Field(ge=0,le=2147483647)
    _ids=field_validator('request_id','player_id','entry_id')(canonical_id)
class Review(Proposal):
    title:str=Field(max_length=1000);source_title:str=Field(max_length=1000)
    policy_revision:int=Field(ge=0,le=2147483647)
    status:Literal['pending','ready','delivered','completed','failed','rejected','expired','uncertain']
    created_at:float=Field(ge=0,allow_inf_nan=False);expires_at:float=Field(ge=0,allow_inf_nan=False)
    delivered_at:float|None=Field(ge=0,allow_inf_nan=False);resolved_at:float|None=Field(ge=0,allow_inf_nan=False)
    result_code:Literal['applied','changed','unavailable']|None
    @model_validator(mode='after')
    def coherent(self):
        if self.expires_at-self.created_at!=control.TTL or (self.delivered_at is not None and self.delivered_at<self.created_at) or (self.resolved_at is not None and self.resolved_at<self.created_at):raise ValueError('Invalid expiry')
        if (self.delivered_at is not None)!=(self.status in ('delivered','completed','failed','uncertain')):raise ValueError('Invalid delivery')
        if (self.resolved_at is not None)!=(self.status in ('completed','failed','rejected','expired','uncertain')):raise ValueError('Invalid resolution')
        if (self.result_code=='applied')!=(self.status=='completed') or (self.result_code in ('changed','unavailable'))!=(self.status=='failed'):raise ValueError('Invalid result')
        return self

def _row(session,identifier):return session.execute(text('SELECT * FROM agent_local_start_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(item):
    data=dict(item);data['request_id']=data.pop('id');data.pop('claim_hash');return Review.model_validate(data)
def _expire(session):
    now=time.time()
    session.execute(text("UPDATE agent_local_start_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','ready') AND expires_at<=:now"),{'now':now})
    unknown=session.execute(text("UPDATE agent_local_start_requests SET status='uncertain',resolved_at=:now,claim_hash=NULL WHERE status='delivered' AND delivered_at<=:cutoff"),{'now':now,'cutoff':now-control.UNCERTAIN}).rowcount
    if unknown:
        session.execute(text("UPDATE agent_local_start_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','ready')"),{'now':now})
        session.execute(text("UPDATE agent_local_control_requests SET status='expired',resolved_at=:now WHERE status IN ('pending','ready')"),{'now':now})
def context(session):
    item=session.execute(text('SELECT * FROM idle_player_presence WHERE id=1')).mappings().one_or_none();lease=_lease(session);now=time.time()
    if not item or not 0<=now-item['reported_at']<=PRESENCE_TTL or (lease and lease['expires_unix']>now):raise HTTPException(409,'Neaktivní místní přehrávač není dostupný nebo již někdo přehrává.')
    state=_state(session);rules=session.get(PlaylistRules,'main');return {'player_id':item['player_id'],'transition':item['transition'],'reported_at':item['reported_at'],'playlist_revision':state.revision,'rules_revision':rules.revision if rules else 0,'lease_epoch':session.execute(text('SELECT revision FROM idle_player_epoch WHERE id=1')).scalar_one()}
def check(data,session):
    current=context(session)
    if any(getattr(data,k)!=current[k] for k in ('player_id','transition','playlist_revision','rules_revision','lease_epoch')):raise HTTPException(409,'Přehrávač nebo playlist se změnil; načtěte stav znovu.')
    listing=_view_playlist(session);entry=next((e for e in listing if e['id']==data.entry_id),None)
    if entry is None or not all(entry[key] for key in ('approved','source_current','lyric_current','file_present')):raise HTTPException(409,'Vybraná skladba není aktuálně přehratelná.')
    return entry
def _view_playlist(session):return playlist_view(session,_state(session))['entries']
def lookup(identifier,session):
    control._id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);control._expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    result=_view(item);session.commit();return result
def submit(data,session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);control._expire(session);old=_row(session,data.request_id)
    keys=('player_id','entry_id','transition','playlist_revision','rules_revision','lease_epoch')
    if old:
        if any(old[k]!=getattr(data,k) for k in keys):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        result=_view(old);session.commit();return result
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status IN ('pending','ready','delivered') THEN 1 ELSE 0 END) open FROM agent_local_start_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['open'] or 0)>=MAX_OPEN:raise HTTPException(409,'Seznam žádostí je plný.')
    entry=check(data,session);setting=control.policy(session);stamp=time.time();args=data.model_dump()
    args.update(title=entry['title'],source_title=entry['source_title'],policy=setting['revision'],status='ready' if setting['mode']=='direct' else 'pending',created=stamp,expires=stamp+control.TTL)
    session.execute(text('''INSERT INTO agent_local_start_requests(id,player_id,entry_id,transition,playlist_revision,rules_revision,lease_epoch,title,source_title,policy_revision,status,created_at,expires_at)
        VALUES(:request_id,:player_id,:entry_id,:transition,:playlist_revision,:rules_revision,:lease_epoch,:title,:source_title,:policy,:status,:created,:expires)'''),args)
    result=_view(_row(session,data.request_id));session.commit();return result

def deliver(session,sample):
    _expire(session);control._expire(session)
    if session.execute(text("SELECT 1 FROM agent_local_start_requests WHERE status='delivered' UNION ALL SELECT 1 FROM agent_local_control_requests WHERE status='delivered' LIMIT 1")).first():return None
    setting=control.policy(session)
    for item in session.execute(text("SELECT * FROM agent_local_start_requests WHERE status='ready' AND player_id=:player ORDER BY created_at,id LIMIT 50"),{'player':sample.player_id}).mappings().all():
        request=_view(item)
        try:
            if item['policy_revision']!=setting['revision']:raise HTTPException(409,'Nastavení se změnilo.')
            check(request,session)
        except HTTPException:
            session.execute(text("UPDATE agent_local_start_requests SET status='expired',resolved_at=:now WHERE id=:id"),{'now':time.time(),'id':item['id']});continue
        claim=secrets.token_urlsafe(32);stamp=time.time()
        session.execute(text("UPDATE agent_local_start_requests SET status='delivered',delivered_at=:now,claim_hash=:hash WHERE id=:id AND status='ready'"),{'now':stamp,'hash':sha256(claim.encode('ascii')).hexdigest(),'id':item['id']})
        return {'request_id':item['id'],'claim':claim,'player_id':item['player_id'],'entry_id':item['entry_id'],'transition':item['transition'],'playlist_revision':item['playlist_revision'],'rules_revision':item['rules_revision'],'lease_epoch':item['lease_epoch']}
    return None

def validate_backup(db):
    items=db.execute('SELECT * FROM agent_local_start_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(items)>MAX_REQUESTS:raise ValueError('Too many requests')
    settings=db.execute('SELECT revision FROM agent_local_control_policy WHERE id=1').fetchone();revision=settings['revision'] if settings else 0
    epoch=db.execute('SELECT revision FROM idle_player_epoch WHERE id=1').fetchone()
    if epoch is None or type(epoch['revision']) is not int or not 0<=epoch['revision']<=2147483647:raise ValueError('Invalid player epoch')
    if db.execute("SELECT (SELECT count(*) FROM agent_local_control_requests WHERE status='delivered')+(SELECT count(*) FROM agent_local_start_requests WHERE status='delivered')").fetchone()[0]>1:raise ValueError('Multiple delivered commands')
    for item in items:
        value=_view(item)
        if value.policy_revision>revision or value.lease_epoch>epoch['revision']:raise ValueError('Future policy or player epoch')
        if (item['claim_hash'] is not None)!=(value.status=='delivered') or (item['claim_hash'] is not None and (len(item['claim_hash'])!=64 or any(c not in '0123456789abcdef' for c in item['claim_hash']))):raise ValueError('Invalid claim')
    if sum(item['status'] in ('pending','ready','delivered') for item in items)>MAX_OPEN:raise ValueError('Too many open requests')

@router.post('/presence')
def report_presence(data:Presence,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));now=time.time();lease=_lease(session)
    if lease and lease['expires_unix']>now:raise HTTPException(409,'Jiný přehrávač již používá playlist.')
    item=session.execute(text('SELECT * FROM idle_player_presence WHERE id=1')).mappings().one_or_none();digest=sha256(data.secret.encode('ascii')).hexdigest()
    if item and 0<=now-item['reported_at']<=PRESENCE_TTL and (item['player_id']!=data.player_id or not compare_digest(item['secret_hash'],digest)):raise HTTPException(409,'Jiná karta již čeká na příkaz.')
    if item and item['player_id']==data.player_id and not compare_digest(item['secret_hash'],digest):raise HTTPException(409,'Relaci nelze ověřit.')
    if item and item['player_id']==data.player_id and data.transition<item['transition']:raise HTTPException(409,'Stav přehrávače je starší než předchozí hlášení.')
    session.execute(text('''INSERT INTO idle_player_presence(id,player_id,secret_hash,transition,reported_at) VALUES(1,:id,:hash,:transition,:now)
        ON CONFLICT(id) DO UPDATE SET player_id=:id,secret_hash=:hash,transition=:transition,reported_at=:now'''),{'id':data.player_id,'hash':digest,'transition':data.transition,'now':now})
    command=deliver(session,data);session.commit();return {'valid_for_seconds':PRESENCE_TTL,**({'command':command} if command else {})}
@router.post('/presence/release')
def release_presence(data:Presence,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));item=session.execute(text('SELECT player_id,secret_hash FROM idle_player_presence WHERE id=1')).mappings().one_or_none()
    matched=bool(item and item['player_id']==data.player_id and compare_digest(item['secret_hash'],sha256(data.secret.encode('ascii')).hexdigest()))
    if matched:session.execute(text('DELETE FROM idle_player_presence WHERE id=1'))
    session.commit();return {'released':matched}
@router.get('/context')
def read_context(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN'));return context(session)
@router.get('/requests',response_model=list[Review])
def list_requests(response:Response,status:Literal['pending','ready','delivered','completed','failed','rejected','expired','uncertain']='pending',limit:int=Query(default=50,ge=1,le=50),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));_expire(session);control._expire(session)
    result=[_view(item) for item in session.execute(text('SELECT * FROM agent_local_start_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()];session.commit();return result
@router.get('/requests/{identifier}',response_model=Review)
def read_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)
@router.post('/requests/{identifier}/accept',response_model=Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    control._id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);control._expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']=='ready':result=_view(item);session.commit();return result
    setting=control.policy(session)
    if item['status']!='pending' or setting['mode']!='review' or setting['revision']!=item['policy_revision']:raise HTTPException(409,'Žádost nebo režim se změnily.')
    check(_view(item),session);session.execute(text("UPDATE agent_local_start_requests SET status='ready' WHERE id=:id"),{'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/reject',response_model=Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    control._id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);control._expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status'] not in ('pending','ready','rejected'):raise HTTPException(409,'Žádost již nelze zamítnout.')
    if item['status']!='rejected':session.execute(text("UPDATE agent_local_start_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':time.time()})
    result=_view(_row(session,identifier));session.commit();return result
@router.post('/requests/{identifier}/ack',response_model=Review)
def acknowledge(identifier:str,data:control.Ack,session:Session=Depends(session_for_request)):
    control._id(identifier);session.execute(text('BEGIN IMMEDIATE'));_expire(session);control._expire(session);item=_row(session,identifier)
    if item is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if item['status']!='delivered' or not compare_digest(item['claim_hash'],sha256(data.claim.encode('ascii')).hexdigest()):raise HTTPException(409,'Příkaz již nelze potvrdit.')
    session.execute(text("UPDATE agent_local_start_requests SET status=:status,result_code=:code,resolved_at=:now,claim_hash=NULL WHERE id=:id"),{'status':'completed' if data.result=='applied' else 'failed','code':data.result,'now':time.time(),'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result
