"""Atomic, idempotent changes to saved VST3 parameter settings.

These operations change only saved values. They do not load a plugin, apply
settings to a running effect, render audio, or prove that a plugin is safe.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from newsrs.models import Vst3ParameterSetting
from newsrs.music_styles import canonical_id
from newsrs.vst3_parameters import decode_parameters, encode_parameters
from newsrs.vst3_settings import SettingInput, _view
from newsrs.vst3_settings_schema import MAX_PER_EFFECT, MAX_SETTINGS, clean_name
from newsrs.visual_media import _now

MAX_REQUESTS=100000

class Setting(SettingInput):
    id: str
    created_at: str = Field(min_length=20,max_length=40)
    _id=field_validator('id')(canonical_id)
    @field_validator('name', mode='before')
    @classmethod
    def stored_name(cls,value):
        if not isinstance(value,str) or clean_name(value)!=value:raise ValueError('Invalid stored name')
        return value
    @field_validator('created_at')
    @classmethod
    def date(cls,value):
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.utcoffset()!=timedelta(0):raise ValueError('Invalid timestamp')
        return value

class SettingContext(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    setting: Setting
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    @model_validator(mode='after')
    def matches(self):
        if digest(self.setting)!=self.snapshot_sha256:raise ValueError('Snapshot does not match')
        return self

class Create(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id: str
    setting: SettingInput
    _id=field_validator('request_id')(canonical_id)

class Delete(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id: str
    setting_id: str
    expected_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    _ids=field_validator('request_id','setting_id')(canonical_id)

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id: str
    operation: Literal['create','delete']
    setting: Setting
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    created_at: str = Field(min_length=20,max_length=40)
    _id=field_validator('id')(canonical_id)
    @field_validator('created_at')
    @classmethod
    def date(cls,value):
        parsed=datetime.fromisoformat(value)
        if parsed.utcoffset()!=timedelta(0) or parsed.isoformat()!=value:raise ValueError('Invalid timestamp')
        return value
    @model_validator(mode='after')
    def matches(self):
        if digest(self.setting)!=self.snapshot_sha256:raise ValueError('Snapshot does not match')
        return self


def _canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)

def _normalized(data):
    value=data.model_dump()
    value['parameters']=decode_parameters(encode_parameters(value['parameters']))
    return value

def digest(setting):
    return sha256(_canonical(_normalized(setting)).encode('utf-8')).hexdigest()

def context(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID nastavení.') from None
    row=session.get(Vst3ParameterSetting,identifier)
    if row is None:raise HTTPException(404,'Nastavení nebylo nalezeno.')
    value=Setting.model_validate(_view(row))
    return SettingContext(setting=value,snapshot_sha256=digest(value))

def _row(session,identifier):
    return session.execute(text('SELECT * FROM agent_vst3_setting_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()

def _decode(row):
    try:
        data=json.loads(row['snapshot_json'])
        setting=Setting.model_validate(data)
        if _canonical(_normalized(setting))!=row['snapshot_json']:raise ValueError('Noncanonical snapshot')
        return Receipt(id=row['id'],operation=row['operation'],setting=setting,snapshot_sha256=digest(setting),created_at=row['created_at'])
    except (ValueError,TypeError,KeyError,RecursionError):
        raise ValueError('Invalid request receipt') from None

def get(session,identifier):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatné UUID žádosti.') from None
    row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    return _decode(row)

def _existing(session,identifier,operation,encoded):
    row=_row(session,identifier)
    if row is None:return None
    if (row['operation'],row['input_json'])!=(operation,encoded):raise HTTPException(409,'UUID již patří jiné žádosti.')
    return _decode(row)

def _record(session,identifier,operation,encoded,setting):
    if session.execute(text('SELECT count(*) FROM agent_vst3_setting_requests')).scalar_one()>=MAX_REQUESTS:
        raise HTTPException(409,'Historie agentních změn nastavení je plná.')
    session.execute(text('''INSERT INTO agent_vst3_setting_requests(id,operation,input_json,snapshot_json,created_at)
        VALUES (:id,:operation,:input,:snapshot,:created)'''),{'id':identifier,'operation':operation,'input':encoded,'snapshot':_canonical(_normalized(setting)),'created':_now()})
    return get(session,identifier)

def create(session,data):
    encoded=_canonical(_normalized(data.setting));session.execute(text('BEGIN IMMEDIATE'))
    old=_existing(session,data.request_id,'create',encoded)
    if old is not None:session.commit();return old
    setting=data.setting
    same=(Vst3ParameterSetting.snapshot_signature==setting.snapshot_signature,Vst3ParameterSetting.class_id==setting.class_id)
    if session.scalar(select(func.count()).select_from(Vst3ParameterSetting))>=MAX_SETTINGS or session.scalar(select(func.count()).select_from(Vst3ParameterSetting).where(*same))>=MAX_PER_EFFECT:
        raise HTTPException(409,'Byl dosažen limit uložených nastavení.')
    row=Vst3ParameterSetting(name=setting.name,name_key=setting.name.casefold(),snapshot_signature=setting.snapshot_signature,
        class_id=setting.class_id,parameters_json=encode_parameters([x.model_dump() for x in setting.parameters]),tail_seconds=setting.tail_seconds)
    session.add(row)
    try:
        session.flush();snapshot=Setting.model_validate(_view(row));result=_record(session,data.request_id,'create',encoded,snapshot);session.commit();return result
    except IntegrityError:
        session.rollback();raise HTTPException(409,'Nastavení s tímto názvem pro stejný efekt už existuje.') from None

def delete(session,data):
    encoded=_canonical({'setting_id':data.setting_id,'expected_sha256':data.expected_sha256})
    session.execute(text('BEGIN IMMEDIATE'));old=_existing(session,data.request_id,'delete',encoded)
    if old is not None:session.commit();return old
    current=context(session,data.setting_id)
    if current.snapshot_sha256!=data.expected_sha256:raise HTTPException(409,'Nastavení se změnilo; načtěte je znovu.')
    row=session.get(Vst3ParameterSetting,data.setting_id);session.delete(row);session.flush()
    result=_record(session,data.request_id,'delete',encoded,current.setting);session.commit();return result

def validate_backup(db):
    rows=db.execute('SELECT * FROM agent_vst3_setting_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(rows)>MAX_REQUESTS:raise ValueError('Too many requests')
    for row in rows:
        receipt=_decode(row)
        input_value=json.loads(row['input_json'])
        if _canonical(input_value)!=row['input_json']:raise ValueError('Noncanonical input')
        if receipt.operation=='create':
            validated=SettingInput.model_validate(input_value)
            if _normalized(validated)!=_normalized(SettingInput.model_validate(receipt.setting.model_dump(exclude={'id','created_at'}))):raise ValueError('Creation mismatch')
        else:
            if set(input_value)!={'setting_id','expected_sha256'} or input_value['setting_id']!=receipt.setting.id or input_value['expected_sha256']!=receipt.snapshot_sha256:
                raise ValueError('Deletion mismatch')
