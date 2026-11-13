"""Atomic agent prompt creation with an immutable receipt and safe replay."""
from datetime import datetime, timezone
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.alert_history import timestamp
from newsrs.models import PromptTemplate,PromptRevision
from newsrs.music_styles import canonical_id
from newsrs.prompts import PromptCreate,clean_text

MAX_RECEIPTS=100000
class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    prompt_id:str
    revision_id:str
    name:str=Field(min_length=1,max_length=160)
    instruction:str=Field(min_length=1,max_length=12000)
    created_at:str
    _ids=field_validator('prompt_id','revision_id')(canonical_id)
    @field_validator('name','instruction')
    @classmethod
    def canonical_text(cls,value):
        if clean_text(value)!=value:raise ValueError('Invalid text')
        return value
    @field_validator('created_at')
    @classmethod
    def canonical_time(cls,value):
        if timestamp(value)!=value:raise ValueError('Invalid timestamp')
        return value

def _row(session,prompt_id):
    return session.execute(text('''SELECT c.prompt_id,c.revision_id,c.original_name AS name,c.created_at,r.instruction
        FROM agent_prompt_creations c JOIN prompt_revisions r ON r.id=c.revision_id WHERE c.prompt_id=:id'''),{'id':prompt_id}).mappings().one_or_none()

def lookup(prompt_id,session:Session):
    canonical_id(prompt_id);row=_row(session,prompt_id)
    if row is None:raise HTTPException(404,'Potvrzení vytvoření promptu nebylo nalezeno.')
    return Receipt.model_validate(dict(row))

def create(prompt_id,data:PromptCreate,session:Session):
    canonical_id(prompt_id);session.execute(text('BEGIN IMMEDIATE'))
    row=_row(session,prompt_id)
    if row is not None:
        receipt=Receipt.model_validate(dict(row))
        if (receipt.name,receipt.instruction)!=(data.name,data.instruction):raise HTTPException(409,'Identifikátor již patří jinému zadání.')
        session.commit();return receipt
    if session.get(PromptTemplate,prompt_id) is not None:raise HTTPException(409,'Identifikátor již patří existujícímu promptu bez tohoto potvrzení.')
    if session.execute(text('SELECT count(*) FROM agent_prompt_creations')).scalar_one()>=MAX_RECEIPTS:raise HTTPException(409,'Historie žádostí je plná.')
    template=PromptTemplate(id=prompt_id,name=data.name,enabled=True);session.add(template);session.flush()
    revision=PromptRevision(template_id=prompt_id,sequence=1,instruction=data.instruction,origin='local');session.add(revision);session.flush()
    session.execute(text('INSERT INTO agent_prompt_creations(prompt_id,revision_id,original_name,created_at) VALUES(:id,:revision,:name,:created)'),
        {'id':prompt_id,'revision':revision.id,'name':data.name,'created':timestamp(datetime.now(timezone.utc).isoformat())})
    result=lookup(prompt_id,session);session.commit();return result

def validate_backup(db):
    rows=db.execute('SELECT * FROM agent_prompt_creations LIMIT ?', (MAX_RECEIPTS+1,)).fetchall()
    if len(rows)>MAX_RECEIPTS:raise ValueError('Too many receipts')
    for row in rows:
        revision=db.execute('SELECT template_id,sequence,instruction,origin FROM prompt_revisions WHERE id=?',(row['revision_id'],)).fetchone()
        if not revision or revision['template_id']!=row['prompt_id'] or revision['sequence']!=1 or revision['origin']!='local':raise ValueError('Invalid creation revision')
        Receipt(prompt_id=row['prompt_id'],revision_id=row['revision_id'],name=row['original_name'],instruction=revision['instruction'],created_at=row['created_at'])
