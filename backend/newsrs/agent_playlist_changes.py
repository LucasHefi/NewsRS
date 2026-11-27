"""Recoverable and user-configurable review of agent playlist entry edits."""
from datetime import datetime, timezone
import json
import os
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.alert_history import timestamp
from newsrs.feeds import session_for_request
from newsrs.models import PlaylistEntry
from newsrs.music_styles import canonical_id
from newsrs.playlist import MAX_ENTRIES, _entries, _record, _state, _valid_source
from newsrs.music_encoding import audio_name
from newsrs.tracks import _latest_decision, _open_artifact, _track
from newsrs.db import default_database_path

router=APIRouter(prefix='/api/v1/agent-playlist-entries',tags=['agent-playlist-entries'])
MAX_REQUESTS=10000
MAX_PENDING=100


class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode: Literal['direct','review']
    expected_revision: int=Field(ge=0,lt=2147483647)


class ChangeInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id: str=Field(min_length=36,max_length=36)
    expected_revision: int=Field(ge=0,lt=2147483647)
    action: Literal['add','remove','reorder']
    artifact_id: str | None = None
    expected_sha256: str | None = Field(default=None,pattern=r'^[a-f0-9]{64}$')
    entry_id: str | None = None
    entry_ids: list[str] | None = Field(default=None,max_length=1000)

    @field_validator('request_id','artifact_id','entry_id')
    @classmethod
    def valid_id(cls,value):
        return canonical_id(value) if value is not None else None

    @field_validator('entry_ids')
    @classmethod
    def valid_ids(cls,value):
        if value is not None:
            for item in value: canonical_id(item)
            if len(set(value))!=len(value): raise ValueError('Duplicitní položka.')
        return value

    @model_validator(mode='after')
    def shape(self):
        if self.action=='add' and (self.artifact_id is None or self.expected_sha256 is None or self.entry_id is not None or self.entry_ids is not None): raise ValueError('Neplatná žádost.')
        if self.action=='remove' and (self.entry_id is None or self.artifact_id is not None or self.expected_sha256 is not None or self.entry_ids is not None): raise ValueError('Neplatná žádost.')
        if self.action=='reorder' and (self.entry_ids is None or self.artifact_id is not None or self.expected_sha256 is not None or self.entry_id is not None): raise ValueError('Neplatná žádost.')
        return self


class ChangeView(ChangeInput):
    policy_revision: int=Field(ge=0,le=2147483647)
    status: Literal['pending','accepted','rejected']
    result_revision: int | None
    changed: bool | None
    created_at: str
    resolved_at: str | None

    @model_validator(mode='after')
    def consistent(self):
        if timestamp(self.created_at)!=self.created_at or (self.resolved_at is not None and timestamp(self.resolved_at)!=self.resolved_at): raise ValueError('Neplatný čas.')
        if self.status in ('pending','rejected'):
            if self.result_revision is not None or self.changed is not None or (self.resolved_at is None)!=(self.status=='pending'): raise ValueError('Neplatný stav.')
        elif (self.resolved_at is None or self.changed is None or self.result_revision!=self.expected_revision+int(self.changed)):
            raise ValueError('Neplatný výsledek.')
        if self.status=='accepted' and self.action!='reorder' and self.changed is False: raise ValueError('Neplatný výsledek.')
        return self


def _now():return timestamp(datetime.now(timezone.utc).isoformat())


def policy(session):
    row=session.execute(text('SELECT revision,mode FROM agent_playlist_entry_policy WHERE id=1')).mappings().one_or_none()
    return dict(row) if row else {'revision':0,'mode':'direct'}


def require_direct(session):
    if policy(session)['mode']!='direct':
        raise HTTPException(409,'Změna playlistu vyžaduje uživatelskou kontrolu; vytvořte žádost.')


def _row(session,identifier):
    return session.execute(text('SELECT * FROM agent_playlist_entry_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()


def _payload(data):
    return json.dumps({'artifact_id':data.artifact_id,'expected_sha256':data.expected_sha256,'entry_id':data.entry_id,'entry_ids':data.entry_ids},ensure_ascii=True,separators=(',',':'),sort_keys=True)


def _view(row):
    data=dict(row)
    payload=json.loads(data.pop('payload_json'))
    data['request_id']=data.pop('id')
    if data['changed'] is not None:
        if type(data['changed']) is not int or data['changed'] not in (0,1): raise ValueError
        data['changed']=bool(data['changed'])
    return ChangeView.model_validate({**data,**payload})


def lookup(identifier,session):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    return _view(row)


def _prepare_audio(data,session):
    if data.action!='add': return None
    artifact,_=_track(session,data.artifact_id)
    metadata=(artifact.id,artifact.sha256,artifact.size_bytes)
    fd=_open_artifact(artifact)
    try:return (fd,metadata,os.fstat(fd))
    except BaseException:os.close(fd);raise


def _check_shape(data,session):
    state=_state(session,data.expected_revision);entries=_entries(session)
    if data.action=='add':
        artifact,job=_track(session,data.artifact_id)
        if artifact.sha256!=data.expected_sha256:raise HTTPException(409,'Otisk skladby se změnil; načtěte ji znovu.')
        decision=_latest_decision(session,artifact.id)
        source,lyric=_valid_source(session,job)
        if not decision or decision.decision!='approved' or not source or not lyric:raise HTTPException(409,'Skladba, její text nebo zdroj nejsou aktuálně schválené.')
        if len(entries)>=MAX_ENTRIES:raise HTTPException(409,'Playlist má maximální počet 1 000 skladeb.')
        if any(entry.artifact_id==artifact.id for entry in entries):raise HTTPException(409,'Skladba už v playlistu je.')
    elif data.action=='remove':
        if not any(entry.id==data.entry_id for entry in entries):raise HTTPException(404,'Položka nebyla nalezena.')
    else:
        if len(data.entry_ids)!=len(entries) or set(data.entry_ids)!={entry.id for entry in entries}:raise HTTPException(409,'Pořadí musí obsahovat právě všechny aktuální položky.')
    return state,entries


def _apply(data,session,prepared):
    state,entries=_check_shape(data,session)
    changed=True
    if data.action=='add':
        if prepared is None:raise HTTPException(409,'Zvukový soubor nelze ověřit.')
        fd,metadata,before=prepared
        artifact,_=_track(session,data.artifact_id)
        if (artifact.id,artifact.sha256,artifact.size_bytes)!=metadata:raise HTTPException(409,'Záznam skladby se mezitím změnil.')
        try:path_info=(default_database_path().parent/'music-artifacts'/audio_name(artifact.id, artifact.audio_format)).lstat()
        except OSError:raise HTTPException(409,'Zvukový soubor již není dostupný.') from None
        after=os.fstat(fd)
        if ((before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns)
            or (after.st_dev,after.st_ino)!=(path_info.st_dev,path_info.st_ino)):
            raise HTTPException(409,'Zvukový soubor se během kontroly změnil.')
        session.add(PlaylistEntry(artifact_id=artifact.id,position=entries[-1].position+1 if entries else 0))
        _record(session,state,'added',artifact.id,agent=True)
    elif data.action=='remove':
        entry=next(entry for entry in entries if entry.id==data.entry_id);artifact_id=entry.artifact_id
        session.delete(entry);_record(session,state,'removed',artifact_id,agent=True)
    else:
        changed=data.entry_ids!=[entry.id for entry in entries]
        if changed:
            existing={entry.id:entry for entry in entries};base=entries[-1].position+1 if entries else 0
            for index,entry in enumerate(entries):entry.position=base+index
            session.flush()
            for index,identifier in enumerate(data.entry_ids):existing[identifier].position=index
            _record(session,state,'reordered',None,agent=True)
    updated=session.execute(text("UPDATE agent_playlist_entry_requests SET status='accepted',result_revision=:revision,changed=:changed,resolved_at=:stamp WHERE id=:id AND status='pending'"),
                            {'revision':state.revision,'changed':int(changed),'stamp':_now(),'id':data.request_id})
    if updated.rowcount!=1:raise HTTPException(409,'Žádost se mezitím změnila.')


def submit(data:ChangeInput,session:Session):
    # A completed UUID remains recoverable even if its source file later vanishes.
    old=_row(session,data.request_id)
    if old:
        session.rollback();session.execute(text('BEGIN IMMEDIATE'))
        old=_row(session,data.request_id)
        if old is None: raise HTTPException(409,'Žádost se mezitím změnila.')
        result=_view(old)
        if (result.action,result.expected_revision,_payload(result))!=(data.action,data.expected_revision,_payload(data)):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
        session.commit();return result
    prepared=None
    try:
        prepared=_prepare_audio(data,session);session.rollback();session.execute(text('BEGIN IMMEDIATE'))
        old=_row(session,data.request_id)
        if old:
            result=_view(old)
            if (result.action,result.expected_revision,_payload(result))!=(data.action,data.expected_revision,_payload(data)):raise HTTPException(409,'Identifikátor již patří jiné žádosti.')
            session.commit();return result
        setting=policy(session)
        counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending FROM agent_playlist_entry_requests")).mappings().one()
        if counts['total']>=MAX_REQUESTS or (setting['mode']=='review' and (counts['pending'] or 0)>=MAX_PENDING):raise HTTPException(409,'Seznam žádostí je plný.')
        _check_shape(data,session)
        session.execute(text('''INSERT INTO agent_playlist_entry_requests(id,action,expected_revision,payload_json,policy_revision,status,created_at)
            VALUES(:id,:action,:revision,:payload,:policy,'pending',:stamp)'''),
            {'id':data.request_id,'action':data.action,'revision':data.expected_revision,'payload':_payload(data),'policy':setting['revision'],'stamp':_now()})
        if setting['mode']=='direct':_apply(data,session,prepared)
        result=_view(_row(session,data.request_id));session.commit();return result
    finally:
        if prepared is not None:os.close(prepared[0])


def validate_backup(db):
    policies=db.execute('SELECT * FROM agent_playlist_entry_policy LIMIT 2').fetchall()
    rows=db.execute('SELECT * FROM agent_playlist_entry_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(policies)>1 or len(rows)>MAX_REQUESTS:raise ValueError
    revision=0
    if policies:
        p=dict(policies[0]);revision=p['revision']
        if p['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or p['mode'] not in ('direct','review'):raise ValueError
    current=db.execute("SELECT revision FROM playlist_state WHERE id='main'").fetchone()
    if not current:raise ValueError
    for row in rows:
        item=_view(row)
        if _payload(item)!=row['payload_json'] or item.policy_revision>revision:raise ValueError
        if item.status=='accepted' and item.result_revision>current['revision']:raise ValueError
        if item.status=='accepted' and item.changed:
            event=db.execute('''SELECT p.action,p.artifact_id FROM playlist_events p JOIN playlist_agent_events a ON a.event_id=p.id WHERE p.revision=?''',(item.result_revision,)).fetchone()
            expected={'add':'added','remove':'removed','reorder':'reordered'}[item.action]
            if not event or event['action']!=expected or (item.action=='add' and event['artifact_id']!=item.artifact_id):raise ValueError


@router.get('/settings')
def read_settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return policy(session)


@router.put('/settings')
def update_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));old=policy(session)
    if old['revision']!=data.expected_revision:raise HTTPException(409,'Pravidlo se změnilo; načtěte jej znovu.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_playlist_entry_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''),{'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result


@router.get('/requests',response_model=list[ChangeView])
def list_requests(response:Response,status:Literal['pending','accepted','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return [_view(row) for row in session.execute(text('SELECT * FROM agent_playlist_entry_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'),{'status':status,'limit':limit}).mappings()]


@router.get('/requests/{identifier}',response_model=ChangeView)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=ChangeView)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    item=_view(row)
    if item.status=='accepted':session.rollback();return item
    prepared=None
    try:
        prepared=_prepare_audio(item,session);session.rollback();session.execute(text('BEGIN IMMEDIATE'))
        row=_row(session,identifier)
        if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
        item=_view(row)
        if item.status=='accepted':session.commit();return item
        setting=policy(session)
        if item.status!='pending' or setting['mode']!='review' or setting['revision']!=item.policy_revision:raise HTTPException(409,'Žádost nebo pravidlo se změnily; žádost nelze potvrdit.')
        _apply(item,session,prepared);result=_view(_row(session,identifier));session.commit();return result
    finally:
        if prepared is not None:os.close(prepared[0])


@router.post('/requests/{identifier}/reject',response_model=ChangeView)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='accepted':raise HTTPException(409,'Žádost již byla provedena.')
    if row['status']=='pending':session.execute(text("UPDATE agent_playlist_entry_requests SET status='rejected',resolved_at=:stamp WHERE id=:id"),{'id':identifier,'stamp':_now()})
    result=_view(_row(session,identifier));session.commit();return result
