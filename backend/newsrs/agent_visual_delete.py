"""User-controlled, durable deletion proposals for private visual assets."""
import json
import os
import stat
import sys
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_visual_assets, visual_media
from newsrs.agent_feed_refresh import PolicyInput
from newsrs.feeds import session_for_request
from newsrs.music_styles import canonical_id

router = APIRouter(prefix='/api/v1/agent-visual-deletes', tags=['agent-visual-deletes'])
MAX_REQUESTS = 100000
MAX_PENDING = 100
UNCERTAIN_SECONDS = 120

class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    asset_id: str
    expected_policy_revision: int = Field(ge=0, le=2147483647)
    expected_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    expected_created_at: str = Field(min_length=1, max_length=40)
    _ids = field_validator('request_id', 'asset_id')(canonical_id)
    _date = field_validator('expected_created_at')(agent_visual_assets.Asset.valid_date.__func__)

class Receipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str
    asset_id: str
    snapshot: agent_visual_assets.Asset
    policy_revision: int = Field(ge=0, le=2147483647)
    status: Literal['pending','removing','completed','uncertain','rejected']
    file_removed: bool | None
    directory_synced: bool | None
    created_at: str
    started_at: str | None
    resolved_at: str | None
    _ids = field_validator('id', 'asset_id')(canonical_id)
    @field_validator('created_at','started_at','resolved_at')
    @classmethod
    def date_or_none(cls, value):
        if value is not None:
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() != timedelta(0) or parsed.isoformat() != value:
                raise ValueError('Invalid UTC timestamp')
        return value
    @model_validator(mode='after')
    def coherent(self):
        if self.snapshot.id != self.asset_id: raise ValueError('Asset identity mismatch')
        if (self.started_at is not None) != (self.status in ('removing','completed','uncertain')): raise ValueError('Invalid start')
        if self.status in ('pending', 'removing'):
            if self.resolved_at is not None or self.file_removed is not None or self.directory_synced is not None: raise ValueError('Invalid open request')
        elif self.status in ('uncertain', 'rejected'):
            if self.resolved_at is None or self.file_removed is not None or self.directory_synced is not None: raise ValueError('Invalid request')
        elif self.resolved_at is None or self.file_removed is None or self.directory_synced is None or (not self.file_removed and self.directory_synced):
            raise ValueError('Invalid result')
        return self


def policy(session):
    value = session.execute(text('SELECT revision,mode FROM agent_visual_delete_policy WHERE id=1')).mappings().one_or_none()
    return dict(value) if value else {'revision': 0, 'mode': 'review'}


def _row(session, identifier):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatné UUID žádosti.') from None
    return session.execute(text('SELECT * FROM agent_visual_delete_requests WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def _view(row):
    data = dict(row); data['snapshot'] = json.loads(data.pop('snapshot_json'))
    for name in ('file_removed','directory_synced'):
        if data[name] is not None:
            if type(data[name]) is not int or data[name] not in (0,1): raise ValueError('Invalid outcome')
            data[name] = bool(data[name])
    return Receipt.model_validate(data)


def lookup(session, identifier):
    row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Žádost nebyla nalezena.')
    return _view(row)

def _expire(session):
    now = datetime.now(timezone.utc)
    session.execute(text("UPDATE agent_visual_delete_requests SET status='uncertain',resolved_at=:now WHERE status='removing' AND started_at<=:cutoff"),
                    {'now':now.isoformat(),'cutoff':(now-timedelta(seconds=UNCERTAIN_SECONDS)).isoformat()})

def read(session, identifier):
    session.execute(text('BEGIN IMMEDIATE')); _expire(session)
    result=lookup(session,identifier);session.commit();return result


def _encode(snapshot):
    return json.dumps(snapshot.model_dump(), ensure_ascii=False, sort_keys=True, separators=(',',':'))


def _snapshot(session, proposal):
    snapshot = agent_visual_assets.detail(session, proposal.asset_id)
    if snapshot.sha256 != proposal.expected_sha256 or snapshot.created_at != proposal.expected_created_at:
        raise HTTPException(409, 'Médium se změnilo; načtěte jeho aktuální údaje.')
    return snapshot


def _claim(session, row):
    """Atomically remove the record and persist the in-flight receipt."""
    if sys.platform == 'win32': raise HTTPException(501, 'Agentní odstranění ve Windows zatím není dostupné.')
    receipt = _view(row); asset = agent_visual_assets.detail(session, receipt.asset_id)
    if _encode(asset) != _encode(receipt.snapshot): raise HTTPException(409, 'Médium se změnilo.')
    used = session.execute(text('''SELECT 1 FROM visual_scene_items WHERE asset_id=:id
        UNION ALL SELECT 1 FROM visual_scene_overlays WHERE asset_id=:id LIMIT 1'''), {'id':receipt.asset_id}).first()
    if used: raise HTTPException(409, 'Médium je použito v uložené scéně nebo její historii a nelze je odstranit.')
    # Verify the bytes as well as the stored metadata. A changed file must not
    # be removed merely because its database record still has the old digest.
    fd, verified = visual_media._open_asset({'id':asset.id,'size_bytes':asset.size_bytes,'sha256':asset.sha256}, with_signature=True)
    directory = None
    try:
        directory = visual_media._directory(False)
        info = os.stat(receipt.asset_id + '.bin', dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise HTTPException(409, 'Soubor nelze bezpečně odstranit.')
        identity = (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)
        opened = os.fstat(fd)
        if identity != verified or (opened.st_dev,opened.st_ino,opened.st_size,opened.st_mtime_ns,opened.st_ctime_ns) != verified:
            raise HTTPException(409, 'Soubor se po ověření změnil.')
        session.execute(text('DELETE FROM visual_assets WHERE id=:id'), {'id':receipt.asset_id})
        session.execute(text("UPDATE agent_visual_delete_requests SET status='removing',started_at=:now WHERE id=:id AND status='pending'"), {'id':receipt.id,'now':visual_media._now()})
        session.commit()
        return directory, identity
    except FileNotFoundError:
        if directory is not None: os.close(directory)
        raise HTTPException(409, 'Soubor na disku chybí; záznam zůstal zachován.') from None
    except OSError:
        if directory is not None: os.close(directory)
        raise HTTPException(409, 'Soubor nelze bezpečně odstranit.') from None
    except BaseException:
        if directory is not None: os.close(directory)
        raise
    finally:
        os.close(fd)


def _finish(session, identifier, asset_id, directory, identity):
    removed = False; synced = False
    try:
        info = os.stat(asset_id+'.bin', dir_fd=directory, follow_symlinks=False)
        if (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns) == identity:
            os.unlink(asset_id+'.bin', dir_fd=directory); removed = True
            try: os.fsync(directory); synced = True
            except OSError: pass
    except OSError: pass
    finally: os.close(directory)
    session.execute(text('BEGIN IMMEDIATE'))
    session.execute(text("""UPDATE agent_visual_delete_requests SET status='completed',file_removed=:removed,
        directory_synced=:synced,resolved_at=:now WHERE id=:id AND status='removing'"""),
        {'removed':int(removed),'synced':int(synced),'now':visual_media._now(),'id':identifier})
    result = lookup(session, identifier); session.commit(); return result


def submit(data, session):
    session.execute(text('BEGIN IMMEDIATE')); _expire(session); old = _row(session, data.request_id)
    if old:
        receipt = _view(old)
        if (receipt.asset_id,receipt.policy_revision,receipt.snapshot.sha256,receipt.snapshot.created_at) != (data.asset_id,data.expected_policy_revision,data.expected_sha256,data.expected_created_at):
            raise HTTPException(409, 'UUID již patří jiné žádosti.')
        session.commit(); return receipt
    snapshot = _snapshot(session, data); setting = policy(session)
    if setting['revision'] != data.expected_policy_revision:
        raise HTTPException(409, 'Pravidlo se změnilo; načtěte je znovu.')
    count = session.execute(text("SELECT count(*) AS total, sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) AS pending FROM agent_visual_delete_requests")).mappings().one()
    if count['total'] >= MAX_REQUESTS or (count['pending'] or 0) >= MAX_PENDING: raise HTTPException(409, 'Seznam žádostí je plný.')
    session.execute(text("""INSERT INTO agent_visual_delete_requests(id,asset_id,snapshot_json,policy_revision,status,created_at)
        VALUES(:id,:asset,:snapshot,:revision,'pending',:created)"""),
        {'id':data.request_id,'asset':data.asset_id,'snapshot':_encode(snapshot),'revision':setting['revision'],'created':visual_media._now()})
    if setting['mode']=='direct':
        directory, identity = _claim(session, _row(session, data.request_id))
        return _finish(session, data.request_id, data.asset_id, directory, identity)
    result = lookup(session, data.request_id); session.commit(); return result


def validate_backup(db):
    settings = db.execute('SELECT * FROM agent_visual_delete_policy LIMIT 2').fetchall()
    requests = db.execute('SELECT * FROM agent_visual_delete_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(settings)>1 or len(requests)>MAX_REQUESTS: raise ValueError('Too many requests')
    revision=0
    if settings:
        setting=dict(settings[0]); revision=setting['revision']
        if setting['id']!=1 or type(revision) is not int or not 1<=revision<=2147483647 or setting['mode'] not in ('review','direct'):
            raise ValueError('Invalid policy')
    pending=0
    for row in requests:
        parsed=_view(row)
        if parsed.policy_revision>revision: raise ValueError('Future policy')
        pending+=int(parsed.status=='pending')
        if parsed.status in ('removing','completed','uncertain'):
            if db.execute('SELECT 1 FROM visual_assets WHERE id=?',(parsed.asset_id,)).fetchone():
                raise ValueError('Deleted asset still exists')
    if pending>MAX_PENDING: raise ValueError('Too many requests')


@router.get('/settings')
def read_settings(response:Response, session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'; return policy(session)

@router.put('/settings')
def write_settings(data:PolicyInput, session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE')); old=policy(session)
    if old['revision']!=data.expected_revision: raise HTTPException(409,'Pravidlo se změnilo.')
    if old['mode']!=data.mode:
        session.execute(text('''INSERT INTO agent_visual_delete_policy(id,revision,mode) VALUES(1,:revision,:mode)
            ON CONFLICT(id) DO UPDATE SET revision=:revision,mode=:mode'''), {'revision':old['revision']+1,'mode':data.mode})
    result=policy(session);session.commit();return result

@router.get('/requests',response_model=list[Receipt])
def list_requests(response:Response,status:Literal['pending','removing','completed','uncertain','rejected']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    session.execute(text('BEGIN IMMEDIATE')); _expire(session)
    result=[_view(row) for row in session.execute(text('SELECT * FROM agent_visual_delete_requests WHERE status=:status ORDER BY created_at DESC,id DESC LIMIT :limit'), {'status':status,'limit':limit}).mappings()]
    session.commit();return result

@router.get('/requests/{identifier}',response_model=Receipt)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    result=lookup(session,identifier);session.commit();return result

@router.post('/requests/{identifier}/accept',response_model=Receipt)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] in ('removing','completed','uncertain'):
        result=_view(row);session.commit();return result
    setting=policy(session)
    if row['status']!='pending' or setting['mode']!='review' or row['policy_revision']!=setting['revision']:
        raise HTTPException(409,'Žádost nebo pravidlo se změnily.')
    directory,identity=_claim(session,row)
    return _finish(session,identifier,row['asset_id'],directory,identity)

@router.post('/requests/{identifier}/reject',response_model=Receipt)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row is None: raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status'] not in ('pending','rejected'): raise HTTPException(409,'Žádost již byla předána.')
    if row['status']=='pending':
        session.execute(text("UPDATE agent_visual_delete_requests SET status='rejected',resolved_at=:now WHERE id=:id"),{'id':identifier,'now':visual_media._now()})
    result=lookup(session,identifier);session.commit();return result
