"""Bounded, revision-keyed read access to immutable stream profile drafts."""
from datetime import datetime
from datetime import timezone
import json
from typing import Annotated
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from newsrs.music_styles import canonical_id
from newsrs.stream_profiles import Draft

MAX_REVISION=1000001
class Revision(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    profile_id:str
    revision:int=Field(ge=1,le=MAX_REVISION)
    created_at:str=Field(min_length=1,max_length=40)
    draft:Draft
    _id=field_validator('profile_id')(canonical_id)
    @field_validator('created_at')
    @classmethod
    def date(cls,value):
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:raise ValueError('Missing timezone')
        return value


class RecoverableCreate(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    profile_id:str
    draft:Draft
    _id=field_validator('profile_id')(canonical_id)


class CompleteDraft(Draft):
    model_config=ConfigDict(extra='forbid',strict=True,json_schema_extra={'required':list(Draft.model_fields)})


class RecoverableEdit(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    expected_revision:int=Field(ge=1,le=MAX_REVISION-1)
    draft:CompleteDraft
    _id=field_validator('request_id')(canonical_id)
    @model_validator(mode='before')
    @classmethod
    def complete_draft(cls,value):
        if not isinstance(value,dict) or not isinstance(value.get('draft'),dict) or not set(Draft.model_fields).issubset(value['draft']):
            raise ValueError('Pro změnu je nutný celý aktuální návrh.')
        return value


class EditReceipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    expected_revision:int=Field(ge=1,le=MAX_REVISION-1)
    result:Revision
    _id=field_validator('request_id')(canonical_id)
    @model_validator(mode='after')
    def consistent(self):
        if self.result.revision != self.expected_revision+1: raise ValueError('Invalid result revision')
        return self


def edit_receipt(session, request_id):
    canonical_id(request_id)
    row=session.execute(text('SELECT * FROM agent_stream_edit_receipts WHERE request_id=:id'),{'id':request_id}).mappings().first()
    if row is None: raise HTTPException(404,'Potvrzení úpravy profilu nebylo nalezeno.')
    return EditReceipt(request_id=request_id,expected_revision=row['expected_revision'],
                       result=read_revision(session,row['profile_id'],row['result_revision']))


def edit_recoverable(session, profile_id, data:RecoverableEdit):
    canonical_id(profile_id)
    session.execute(text('BEGIN IMMEDIATE'))
    row=session.execute(text('SELECT * FROM agent_stream_edit_receipts WHERE request_id=:id'),{'id':data.request_id}).mappings().first()
    if row is not None:
        result=edit_receipt(session,data.request_id)
        if result.result.profile_id!=profile_id or result.expected_revision!=data.expected_revision or result.result.draft.model_dump()!=data.draft.model_dump():
            raise HTTPException(409,'Identifikátor požadavku již patří jiné úpravě.')
        session.commit(); return result
    current=session.execute(text('SELECT current_revision FROM stream_profiles WHERE id=:id'),{'id':profile_id}).scalar_one_or_none()
    if current is None: raise HTTPException(404,'Profil nebyl nalezen.')
    if current!=data.expected_revision: raise HTTPException(409,'Profil byl změněn. Načtěte jej znovu.')
    now=datetime.now(timezone.utc).isoformat(); version=current+1
    serialized=json.dumps(data.draft.model_dump(),ensure_ascii=False,sort_keys=True,separators=(',',':'))
    session.execute(text('INSERT INTO stream_profile_revisions (profile_id,sequence,config_json,created_at) VALUES (:id,:version,:config,:now)'),{'id':profile_id,'version':version,'config':serialized,'now':now})
    session.execute(text('UPDATE stream_profiles SET current_revision=:version,updated_at=:now WHERE id=:id'),{'id':profile_id,'version':version,'now':now})
    session.execute(text('INSERT INTO agent_stream_edit_receipts (request_id,profile_id,expected_revision,result_revision) VALUES (:request,:profile,:expected,:result)'),{'request':data.request_id,'profile':profile_id,'expected':current,'result':version})
    result=edit_receipt(session,data.request_id);session.commit();return result


def validate_backup(db):
    for row in db.execute('SELECT * FROM agent_stream_edit_receipts'):
        canonical_id(row['request_id']); canonical_id(row['profile_id'])
        if not 1<=row['expected_revision']<MAX_REVISION or row['result_revision']!=row['expected_revision']+1:
            raise ValueError('Invalid revision')
        for revision in (row['expected_revision'],row['result_revision']):
            item=db.execute('SELECT sequence,config_json,created_at FROM stream_profile_revisions WHERE profile_id=? AND sequence=?',(row['profile_id'],revision)).fetchone()
            if not item: raise ValueError('Missing revision')
            _view(row['profile_id'],item)


def create_recoverable(session, data: RecoverableCreate):
    """Use the caller's UUID as profile identity; initial revision is the receipt."""
    session.execute(text('BEGIN IMMEDIATE'))
    existing=session.execute(text('SELECT config_json FROM stream_profile_revisions WHERE profile_id=:id AND sequence=1'),{'id':data.profile_id}).mappings().first()
    if existing is not None:
        if Draft.model_validate_json(existing['config_json']) != data.draft:
            raise HTTPException(409,'Identifikátor profilu již patří jinému návrhu.')
        result=read_revision(session,data.profile_id,1)
        session.commit()
        return result
    if session.execute(text('SELECT 1 FROM stream_profiles WHERE id=:id'),{'id':data.profile_id}).first():
        raise HTTPException(409,'Profil nemá dostupnou původní verzi.')
    now=datetime.now(timezone.utc).isoformat()
    serialized=json.dumps(data.draft.model_dump(),ensure_ascii=False,sort_keys=True,separators=(',',':'))
    session.execute(text('INSERT INTO stream_profiles (id,current_revision,created_at,updated_at) VALUES (:id,1,:now,:now)'),{'id':data.profile_id,'now':now})
    session.execute(text('INSERT INTO stream_profile_revisions (profile_id,sequence,config_json,created_at) VALUES (:id,1,:config,:now)'),{'id':data.profile_id,'config':serialized,'now':now})
    result=read_revision(session,data.profile_id,1)
    session.commit()
    return result
class Page(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    profile_id:str
    items:Annotated[list[Revision],Field(max_length=25)]
    next_before:int|None=Field(ge=1,le=MAX_REVISION)
    _id=field_validator('profile_id')(canonical_id)
    @model_validator(mode='after')
    def consistent(self):
        if any(x.profile_id!=self.profile_id for x in self.items):raise ValueError('Wrong profile')
        if any(a.revision<=b.revision for a,b in zip(self.items,self.items[1:])):raise ValueError('Invalid order')
        if self.next_before is not None and (not self.items or self.next_before!=self.items[-1].revision):raise ValueError('Invalid cursor')
        return self

def _view(profile_id,row):
    return Revision(profile_id=profile_id,revision=row['sequence'],created_at=row['created_at'],draft=Draft.model_validate_json(row['config_json']))

def read_page(session,profile_id,limit,before):
    session.execute(text('BEGIN'))
    if session.execute(text('SELECT 1 FROM stream_profiles WHERE id=:id'),{'id':profile_id}).first() is None:raise HTTPException(404,'Profil nebyl nalezen.')
    rows=session.execute(text('''SELECT sequence,config_json,created_at FROM stream_profile_revisions
        WHERE profile_id=:id AND (:before IS NULL OR sequence<:before) ORDER BY sequence DESC LIMIT :count'''),{'id':profile_id,'before':before,'count':limit+1}).mappings().all()
    items=[_view(profile_id,row) for row in rows[:limit]]
    return Page(profile_id=profile_id,items=items,next_before=items[-1].revision if len(rows)>limit else None)

def read_revision(session,profile_id,revision):
    row=session.execute(text('SELECT sequence,config_json,created_at FROM stream_profile_revisions WHERE profile_id=:id AND sequence=:revision'),{'id':profile_id,'revision':revision}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'Verze profilu nebyla nalezena.')
    return _view(profile_id,row)
