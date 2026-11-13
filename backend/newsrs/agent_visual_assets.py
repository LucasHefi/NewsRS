"""Scoped metadata and integrity-checked chunk reads for visual assets."""
import base64,binascii,os,sys
from datetime import datetime
from hashlib import sha256
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from newsrs import visual_media
from newsrs.music_styles import canonical_id

MAX_BYTES=1024**3
CHUNK=256*1024
class Capabilities(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    media_files_available:bool

class Asset(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    title:str=Field(min_length=1,max_length=200)
    media_type:Literal['image/png','image/jpeg','image/webp','video/mp4','video/webm']
    size_bytes:int=Field(ge=1,le=MAX_BYTES)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)
    created_at:str=Field(min_length=1,max_length=40)
    _id=field_validator('id')(canonical_id)
    @field_validator('created_at')
    @classmethod
    def valid_date(cls,value):
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:raise ValueError('Missing timezone')
        return value
class Cursor(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    created_at:str=Field(min_length=1,max_length=40)
    id:str
    _id=field_validator('id')(canonical_id)
    _date=field_validator('created_at')(Asset.valid_date.__func__)
class Page(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    items:list[Asset]=Field(max_length=25)
    next_cursor:Cursor|None
    @model_validator(mode='after')
    def valid_order(self):
        for left,right in zip(self.items,self.items[1:]):
            if left.created_at<right.created_at or (left.created_at==right.created_at and left.id>=right.id):raise ValueError('Invalid order')
        if self.next_cursor is not None and (not self.items or (self.next_cursor.created_at,self.next_cursor.id)!=(self.items[-1].created_at,self.items[-1].id)):raise ValueError('Invalid cursor')
        return self
class Chunk(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    asset_id:str
    media_type:Literal['image/png','image/jpeg','image/webp','video/mp4','video/webm']
    offset:int=Field(ge=0,lt=MAX_BYTES)
    total_bytes:int=Field(ge=1,le=MAX_BYTES)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)
    chunk_sha256:str=Field(pattern=r'^[0-9a-f]{64}$',min_length=64,max_length=64)
    base64:str=Field(min_length=4,max_length=4*((CHUNK+2)//3))
    next_offset:int|None=Field(ge=1,lt=MAX_BYTES)
    _id=field_validator('asset_id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        try:raw=base64.b64decode(self.base64,validate=True)
        except (binascii.Error,ValueError):raise ValueError('Invalid bytes') from None
        if not 1<=len(raw)<=CHUNK or base64.b64encode(raw).decode('ascii')!=self.base64 or sha256(raw).hexdigest()!=self.chunk_sha256:raise ValueError('Invalid bytes')
        end=self.offset+len(raw)
        if end>self.total_bytes or self.next_offset!=(end if end<self.total_bytes else None):raise ValueError('Invalid range')
        return self

def _id(identifier):
    try:return canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor média.') from None

def _row(session,identifier):
    row=session.execute(text('SELECT id,title,media_type,size_bytes,sha256,created_at FROM visual_assets WHERE id=:id'),{'id':_id(identifier)}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'Médium nebylo nalezeno.')
    return row

def detail(session,identifier):return Asset.model_validate(dict(_row(session,identifier)))

def listing(session,limit,cursor):
    args={'limit':limit+1,'date':cursor.created_at if cursor else None,'id':cursor.id if cursor else None}
    rows=session.execute(text('''SELECT id,title,media_type,size_bytes,sha256,created_at FROM visual_assets
        WHERE (:date IS NULL OR created_at<:date OR (created_at=:date AND id>:id))
        ORDER BY created_at DESC,id ASC LIMIT :limit'''),args).mappings().all()
    items=[Asset.model_validate(dict(row)) for row in rows[:limit]]
    return Page(items=items,next_cursor=Cursor(created_at=items[-1].created_at,id=items[-1].id) if len(rows)>limit else None)

def read_chunk(session,identifier,offset,length,expected_sha256):
    row=_row(session,identifier);asset=Asset.model_validate(dict(row))
    if offset>0 and expected_sha256 is None:raise HTTPException(422,'Pro další část je nutný očekávaný otisk.')
    if expected_sha256 is not None and expected_sha256!=asset.sha256:raise HTTPException(409,'Otisk média se změnil.')
    if offset>=asset.size_bytes:raise HTTPException(416,'Rozsah není dostupný.')
    if sys.platform=='win32':
        try:fd,verified=visual_media._open_windows_asset(row,with_signature=True)
        except OSError:raise HTTPException(409,'Soubor nelze bezpečně ověřit.') from None
    else:fd,verified=visual_media._open_asset(row,with_signature=True)
    try:
        before=os.fstat(fd)
        if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=verified:raise HTTPException(409,'Soubor se po ověření změnil.')
        os.lseek(fd,offset,os.SEEK_SET);remaining=min(length,asset.size_bytes-offset);parts=[]
        while remaining:
            part=os.read(fd,remaining)
            if not part:raise HTTPException(409,'Soubor se během čtení změnil.')
            parts.append(part);remaining-=len(part)
        after=os.fstat(fd)
        if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):raise HTTPException(409,'Soubor se během čtení změnil.')
        raw=b''.join(parts);end=offset+len(raw)
        return Chunk(asset_id=asset.id,media_type=asset.media_type,offset=offset,total_bytes=asset.size_bytes,sha256=asset.sha256,chunk_sha256=sha256(raw).hexdigest(),base64=base64.b64encode(raw).decode('ascii'),next_offset=end if end<asset.size_bytes else None)
    except OSError:raise HTTPException(409,'Soubor nelze bezpečně přečíst.') from None
    finally:os.close(fd)
