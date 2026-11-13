"""Recoverable library edits with UI-equivalent no-op semantics."""
from datetime import datetime,timezone
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs import music_styles,creation_sets,prompts
from newsrs.alert_history import timestamp
from newsrs.models import MusicStyleRevision,CreationSetRevision,PromptRevision

class PromptContent(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    instruction:str=Field(min_length=1,max_length=12000)
    _instruction=field_validator('instruction')(prompts.clean_text)

class PromptEdit(PromptContent):
    expected_revision_id:str=Field(min_length=36,max_length=36)
    request_id:str=Field(min_length=36,max_length=36)
    _ids=field_validator('expected_revision_id','request_id')(music_styles.canonical_id)

class StyleEdit(music_styles.StyleUpdate):
    model_config=ConfigDict(json_schema_extra={'required':[*music_styles.StyleContent.model_fields,'expected_revision_id','request_id']})
    request_id:str=Field(min_length=36,max_length=36)
    _request=field_validator('request_id')(music_styles.canonical_id)
    @model_validator(mode='before')
    @classmethod
    def complete(cls,value):
        if not isinstance(value,dict) or not set(music_styles.StyleContent.model_fields).union({'expected_revision_id','request_id'}).issubset(value):raise ValueError('Je nutný úplný styl a obě UUID.')
        return value

class SetEdit(creation_sets.SetUpdate):
    model_config=ConfigDict(json_schema_extra={'required':[*creation_sets.SetContent.model_fields,'expected_revision_id','request_id']})
    request_id:str=Field(min_length=36,max_length=36)
    _request=field_validator('request_id')(music_styles.canonical_id)
    @model_validator(mode='before')
    @classmethod
    def complete(cls,value):
        if not isinstance(value,dict) or not set(creation_sets.SetContent.model_fields).union({'expected_revision_id','request_id'}).issubset(value):raise ValueError('Je nutná úplná sada a obě UUID.')
        return value

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    entity_id:str
    expected_revision_id:str
    result_revision_id:str
    sequence:int=Field(ge=1,le=2147483647)
    changed:bool
    created_at:str
    _ids=field_validator('request_id','entity_id','expected_revision_id','result_revision_id')(music_styles.canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if timestamp(self.created_at)!=self.created_at or self.changed==(self.expected_revision_id==self.result_revision_id) or (self.changed and self.sequence<2):
            raise ValueError('Invalid receipt')
        return self

def _spec(kind):
    if kind=='style':return 'agent_style_edit_receipts',MusicStyleRevision,music_styles.StyleContent,'style_id'
    if kind=='set':return 'agent_set_edit_receipts',CreationSetRevision,creation_sets.SetContent,'set_id'
    if kind=='prompt':return 'agent_prompt_edit_receipts',PromptRevision,PromptContent,'template_id'
    raise ValueError('Invalid kind')

def _receipt(row,revision):
    return Receipt(request_id=row['request_id'],entity_id=row['entity_id'],expected_revision_id=row['expected_revision_id'],
                   result_revision_id=row['result_revision_id'],sequence=revision.sequence,changed=bool(row['changed']),created_at=row['created_at'])

def get(kind:Literal['style','set','prompt'],request_id:str,session:Session)->Receipt:
    music_styles.canonical_id(request_id);table,model,content_type,field=_spec(kind)
    row=session.execute(text(f'SELECT * FROM {table} WHERE request_id=:id'),{'id':request_id}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'Potvrzení úpravy nebylo nalezeno.')
    revision=session.get(model,row['result_revision_id']);previous=session.get(model,row['expected_revision_id'])
    if revision is None or previous is None or getattr(revision,field)!=row['entity_id'] or getattr(previous,field)!=row['entity_id'] or type(row['changed']) is not int or row['changed'] not in (0,1) or revision.sequence!=previous.sequence+row['changed']:
        raise HTTPException(500,'Potvrzení úpravy nelze ověřit.')
    if bool(any(getattr(previous,key)!=getattr(revision,key) for key in content_type.model_fields))!=bool(row['changed']) or (kind=='prompt' and row['changed'] and revision.origin!='local'):
        raise HTTPException(500,'Potvrzení úpravy nelze ověřit.')
    return _receipt(row,revision)

def edit(kind:Literal['style','set','prompt'],identifier:str,data:StyleEdit|SetEdit|PromptEdit,session:Session)->Receipt:
    music_styles.canonical_id(identifier);table,model,content_type,field=_spec(kind)
    content=content_type.model_validate(data.model_dump(exclude={'request_id','expected_revision_id'}))
    session.execute(text('BEGIN IMMEDIATE'))
    old=session.execute(text(f'SELECT * FROM {table} WHERE request_id=:id'),{'id':data.request_id}).mappings().one_or_none()
    if old:
        receipt=get(kind,data.request_id,session);revision=session.get(model,receipt.result_revision_id)
        if receipt.entity_id!=identifier or receipt.expected_revision_id!=data.expected_revision_id or any(getattr(revision,key)!=value for key,value in content.model_dump().items()):
            raise HTTPException(409,'Identifikátor požadavku již patří jiné úpravě.')
        session.rollback();return receipt
    if kind=='style':current=music_styles._current(session,identifier)
    elif kind=='set':current=creation_sets._current(session,identifier)
    else:
        prompts.get_template(session,identifier)
        current=prompts.current_revision(session,identifier)
    if current.id!=data.expected_revision_id:raise HTTPException(409,'Položka se mezitím změnila. Načtěte ji znovu.')
    if kind=='set':creation_sets.resolve(session,content)
    changed=any(getattr(current,key)!=value for key,value in content.model_dump().items())
    revision=current
    if changed:
        extra={'origin':'local'} if kind=='prompt' else {}
        revision=model(**{field:identifier},sequence=current.sequence+1,**content.model_dump(),**extra);session.add(revision);session.flush()
    created=timestamp(datetime.now(timezone.utc).isoformat())
    session.execute(text(f'''INSERT INTO {table}(request_id,entity_id,expected_revision_id,result_revision_id,changed,created_at)
        VALUES(:request_id,:entity,:expected,:result,:changed,:created)'''),{'request_id':data.request_id,'entity':identifier,'expected':current.id,'result':revision.id,'changed':int(changed),'created':created})
    result=Receipt(request_id=data.request_id,entity_id=identifier,expected_revision_id=current.id,result_revision_id=revision.id,sequence=revision.sequence,changed=changed,created_at=created)
    session.commit();return result

def validate_backup(db,include_prompt=True):
    for kind in (('style','set','prompt') if include_prompt else ('style','set')):
        table,_,content_type,field=_spec(kind)
        revisions={'style':'music_style_revisions','set':'creation_set_revisions','prompt':'prompt_revisions'}[kind]
        for row in db.execute(f'SELECT * FROM {table}'):
            previous=db.execute(f'SELECT * FROM {revisions} WHERE id=?',(row['expected_revision_id'],)).fetchone()
            result=db.execute(f'SELECT * FROM {revisions} WHERE id=?',(row['result_revision_id'],)).fetchone()
            if previous is None or result is None or type(row['changed']) is not int or row['changed'] not in (0,1):raise ValueError('Invalid receipt')
            receipt=Receipt(request_id=row['request_id'],entity_id=row['entity_id'],expected_revision_id=row['expected_revision_id'],result_revision_id=row['result_revision_id'],sequence=result['sequence'],changed=bool(row['changed']),created_at=row['created_at'])
            if previous[field]!=receipt.entity_id or result[field]!=receipt.entity_id or result['sequence']!=previous['sequence']+row['changed']:raise ValueError('Invalid revisions')
            if kind=='prompt' and receipt.changed and result['origin']!='local':raise ValueError('Invalid prompt origin')
            before={k:previous[k] for k in content_type.model_fields};after={k:result[k] for k in content_type.model_fields}
            for values in (before,after):
                for key in ('enabled','prevent_early_end'):
                    if key in values:
                        if type(values[key]) is not int or values[key] not in (0,1):raise ValueError('Invalid boolean')
                        values[key]=bool(values[key])
                if content_type.model_validate(values).model_dump()!=values:raise ValueError('Invalid content')
            if bool(before!=after)!=receipt.changed:raise ValueError('Invalid changed flag')
