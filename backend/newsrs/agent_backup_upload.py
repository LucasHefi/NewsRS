"""Resumable backup upload receipts; bytes remain private until publication."""
import base64,binascii,os,sys
from datetime import datetime,timedelta,timezone
from hashlib import sha256
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from newsrs import agent_backup_upload_files as files
from newsrs.backup_bundle import BackupError
from newsrs.music_styles import canonical_id

MAX_OPEN=2
MAX_RECEIPTS=10000
UNCERTAIN_SECONDS=86400

class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    size_bytes:int=Field(ge=1,le=files.MAX_UPLOAD)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    _id=field_validator('id')(canonical_id)

class Part(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    offset:int=Field(ge=0,lt=files.MAX_UPLOAD)
    base64:str=Field(min_length=4,max_length=4*((files.CHUNK+2)//3))
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    def content(self):
        try:raw=base64.b64decode(self.base64,validate=True)
        except (ValueError,binascii.Error):raise HTTPException(422,'Neplatná část zálohy.') from None
        if not 1<=len(raw)<=files.CHUNK or base64.b64encode(raw).decode()!=self.base64 or sha256(raw).hexdigest()!=self.sha256:raise HTTPException(422,'Neplatná část zálohy.')
        return raw

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    size_bytes:int=Field(ge=1,le=files.MAX_UPLOAD)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    received_bytes:int=Field(ge=0,le=files.MAX_UPLOAD)
    status:Literal['receiving','publishing','completed','cancelling','cancelled','uncertain','expired']
    created_at:str
    updated_at:str
    _id=field_validator('id')(canonical_id)
    @field_validator('created_at','updated_at')
    @classmethod
    def stamp(cls,value):
        parsed=datetime.fromisoformat(value)
        if parsed.utcoffset()!=timedelta(0) or parsed.isoformat()!=value:raise ValueError('Invalid UTC timestamp')
        return value
    @model_validator(mode='after')
    def coherent(self):
        if self.received_bytes>self.size_bytes or (self.status in ('publishing','completed') and self.received_bytes!=self.size_bytes) or self.updated_at<self.created_at:raise ValueError('Invalid receipt')
        return self

class OpenUploads(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    items:list[Receipt]=Field(max_length=MAX_OPEN)
    @model_validator(mode='after')
    def coherent(self):
        if any(x.status not in ('receiving','publishing','cancelling') for x in self.items) or len({x.id for x in self.items})!=len(self.items):raise ValueError('Invalid uploads')
        return self

def _now():return datetime.now(timezone.utc).isoformat()
def _platform():
    if not sys.platform.startswith('linux'):raise HTTPException(501,'Agentní nahrání zálohy je dostupné pouze v Linuxu.')
def _row(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID přenosu.') from None
    row=session.execute(text('SELECT * FROM agent_backup_uploads WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'Přenos nebyl nalezen.')
    return row
def _view(row):
    data=dict(row);data.pop('stage_dev');data.pop('stage_ino')
    return Receipt.model_validate(data)
def _expire(session):
    cutoff=(datetime.now(timezone.utc)-timedelta(seconds=UNCERTAIN_SECONDS)).isoformat()
    session.execute(text("UPDATE agent_backup_uploads SET status='uncertain',updated_at=MAX(:now,updated_at) WHERE status IN ('publishing','cancelling') AND updated_at<=:cutoff"),{'now':_now(),'cutoff':cutoff})
def read(session,identifier):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);result=_view(_row(session,identifier));session.commit();return result

def list_open(session):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    rows=session.execute(text("SELECT * FROM agent_backup_uploads WHERE status IN ('receiving','publishing','cancelling') ORDER BY created_at,id LIMIT :n"),{'n':MAX_OPEN+1}).mappings().all()
    result=OpenUploads(items=[_view(row) for row in rows]);session.commit();return result

def begin(session,data):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session)
    existing=session.execute(text('SELECT * FROM agent_backup_uploads WHERE id=:id'),{'id':data.id}).mappings().one_or_none()
    if existing:
        result=_view(existing)
        if (result.size_bytes,result.sha256)!=(data.size_bytes,data.sha256):raise HTTPException(409,'UUID již patří jinému přenosu.')
        session.commit();return result
    _platform()
    if session.execute(text('SELECT count(*) FROM agent_backup_uploads')).scalar_one()>=MAX_RECEIPTS:raise HTTPException(409,'Historie přenosů je plná.')
    if session.execute(text("SELECT count(*) FROM agent_backup_uploads WHERE status IN ('receiving','publishing','cancelling')")).scalar_one()>=MAX_OPEN:raise HTTPException(409,'Nejprve dokončete nebo zrušte přenos.')
    try:
        with files.directory() as parent:
            for name in files._name(data.id):
                try:os.stat(name,dir_fd=parent,follow_symlinks=False)
                except FileNotFoundError:continue
                raise HTTPException(409,'UUID již patří souboru.')
            device,inode=files.create_stage(parent,data.id)
    except (OSError,BackupError,files.UnsafeUpload):raise HTTPException(409,'Složku záloh nelze bezpečně ověřit.') from None
    stamp=_now();session.execute(text("INSERT INTO agent_backup_uploads(id,size_bytes,sha256,stage_dev,stage_ino,received_bytes,status,created_at,updated_at) VALUES(:id,:size,:sha,:dev,:ino,0,'receiving',:now,:now)"),{'id':data.id,'size':data.size_bytes,'sha':data.sha256,'dev':device,'ino':inode,'now':stamp})
    result=_view(_row(session,data.id));session.commit();return result

def put(session,identifier,part):
    raw=part.content();session.execute(text('BEGIN IMMEDIATE'));row=_row(session,identifier)
    if row['status']!='receiving':raise HTTPException(409,'Přenos nepřijímá další části.')
    _platform()
    try:
        with files.directory() as parent:received=files.write_part(parent,identifier,(row['stage_dev'],row['stage_ino']),row['received_bytes'],part.offset,raw,row['size_bytes'])
    except (OSError,BackupError,files.UnsafeUpload,files.UploadConflict):raise HTTPException(409,'Část zálohy nelze bezpečně uložit.') from None
    session.execute(text('UPDATE agent_backup_uploads SET received_bytes=:received,updated_at=MAX(:now,updated_at) WHERE id=:id'),{'received':received,'now':_now(),'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result

def _finish(session,identifier,status):
    session.execute(text('BEGIN IMMEDIATE'))
    session.execute(text("UPDATE agent_backup_uploads SET status=:status,updated_at=MAX(:now,updated_at) WHERE id=:id AND status IN ('publishing','cancelling')"),{'status':status,'now':_now(),'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result

def complete(session,identifier):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row['status'] in ('publishing','completed','uncertain','expired'):
        result=_view(row);session.commit();return result
    if row['status']!='receiving' or row['received_bytes']!=row['size_bytes']:raise HTTPException(409,'Přenos není úplný.')
    _platform();size=row['size_bytes'];digest=row['sha256'];identity=(row['stage_dev'],row['stage_ino'])
    session.execute(text("UPDATE agent_backup_uploads SET status='publishing',updated_at=MAX(:now,updated_at) WHERE id=:id"),{'now':_now(),'id':identifier});session.commit()
    result='uncertain'
    try:
        with files.directory() as parent:
            files.link_complete(parent,identifier,identity,size,digest);files.finish_link(parent,identifier,identity)
        result='completed'
    except Exception:pass
    return _finish(session,identifier,result)

def cancel(session,identifier):
    session.execute(text('BEGIN IMMEDIATE'));_expire(session);row=_row(session,identifier)
    if row['status'] in ('cancelling','cancelled','uncertain','expired'):
        result=_view(row);session.commit();return result
    if row['status']!='receiving':raise HTTPException(409,'Přenos již nelze zrušit.')
    _platform();identity=(row['stage_dev'],row['stage_ino']);session.execute(text("UPDATE agent_backup_uploads SET status='cancelling',updated_at=MAX(:now,updated_at) WHERE id=:id"),{'now':_now(),'id':identifier});session.commit()
    result='uncertain'
    try:
        with files.directory() as parent:files.remove_stage(parent,identifier,identity)
        result='cancelled'
    except Exception:pass
    return _finish(session,identifier,result)

def validate_backup(db):
    rows=db.execute('SELECT * FROM agent_backup_uploads LIMIT ?',(MAX_RECEIPTS+1,)).fetchall()
    if len(rows)>MAX_RECEIPTS:raise ValueError('Too many uploads')
    for row in rows:
        if type(row['stage_dev']) is not int or row['stage_dev']<0 or type(row['stage_ino']) is not int or row['stage_ino']<=0:raise ValueError('Invalid stage identity')
    uploads=[_view(row) for row in rows]
    if sum(item.status in ('receiving','publishing','cancelling') for item in uploads)>MAX_OPEN:raise ValueError('Too many open uploads')
