"""Idempotent prompt import and bounded deterministic exports for agents."""
import base64
from datetime import datetime,timezone
from hashlib import sha256
import json
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,ValidationError,field_validator,model_validator
from sqlalchemy import text
from newsrs.alert_history import timestamp
from newsrs.music_styles import canonical_id
from newsrs.prompt_transfer import TransferBundle,MAX_BYTES,MAX_TOTAL_REVISIONS,export_transfer,export_transfer_parts,import_bundle_locked,_unique_pairs

MAX_RECEIPTS=100000
CHUNK=256*1024
MAX_EXPORT=20*1024*1024

def canonical(bundle):
    data=json.dumps(bundle.model_dump(mode='json'),ensure_ascii=False,separators=(',',':')).encode('utf-8')
    if len(data)>MAX_BYTES or sum(len(item.revisions) for item in bundle.prompts)>MAX_TOTAL_REVISIONS:
        raise ValueError('Přenos překračuje limity.')
    return data

class TransferInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    bundle:TransferBundle
    @model_validator(mode='after')
    def bounded(self):canonical(self.bundle);return self
class ImportInput(TransferInput):
    request_id:str
    _id=field_validator('request_id')(canonical_id)

async def parse_request(request,model):
    """Bound the wire representation and reject ambiguous JSON before validation."""
    raw=bytearray()
    async for part in request.stream():
        raw.extend(part)
        if len(raw)>MAX_BYTES+8192:raise HTTPException(413,'Přenos je příliš velký.')
    try:
        value=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Invalid number')))
        return model.model_validate(value)
    except (ValueError,TypeError,UnicodeError,RecursionError,ValidationError):
        raise HTTPException(422,'Přenos není platný nebo překračuje limity.') from None

class PreviewItem(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name:str;enabled:bool;revisions:int;current_instruction:str
class Preview(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    bundle_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    count:int=Field(ge=0,le=200)
    total_revisions:int=Field(ge=0,le=1000)
    prompts:list[PreviewItem]=Field(max_length=200)
class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    id:str
    bundle_sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    prompt_ids:list[str]=Field(max_length=200)
    revision_counts:list[int]=Field(max_length=200)
    total_revisions:int=Field(ge=0,le=1000)
    created_at:str
    _id=field_validator('id')(canonical_id)
    @model_validator(mode='after')
    def coherent(self):
        if timestamp(self.created_at)!=self.created_at or len(self.prompt_ids)!=len(self.revision_counts) or sum(self.revision_counts)!=self.total_revisions or any(type(n) is not int or not 1<=n<=100 for n in self.revision_counts):raise ValueError('Invalid receipt')
        if len(set(self.prompt_ids))!=len(self.prompt_ids):raise ValueError('Duplicate IDs')
        for value in self.prompt_ids:canonical_id(value)
        return self
class ExportChunk(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    format:Literal['json','zip']
    offset:int=Field(ge=0,le=MAX_EXPORT)
    total_bytes:int=Field(ge=0,le=MAX_EXPORT)
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    base64:str=Field(max_length=350000)
    next_offset:int|None=Field(ge=0,le=MAX_EXPORT)
    @model_validator(mode='after')
    def coherent(self):
        data=base64.b64decode(self.base64,validate=True)
        end=self.offset+len(data)
        if self.offset>self.total_bytes or len(data)!=min(CHUNK,self.total_bytes-self.offset) or end>self.total_bytes or self.next_offset!=(end if end<self.total_bytes else None):raise ValueError('Invalid export chunk')
        if self.offset==0 and end==self.total_bytes and sha256(data).hexdigest()!=self.sha256:raise ValueError('Invalid digest')
        return self

def preview(data:TransferInput):
    bundle=data.bundle
    return Preview(bundle_sha256=sha256(canonical(bundle)).hexdigest(),count=len(bundle.prompts),total_revisions=sum(len(p.revisions) for p in bundle.prompts),
        prompts=[PreviewItem(name=p.name,enabled=p.enabled,revisions=len(p.revisions),current_instruction=p.revisions[-1].instruction) for p in bundle.prompts])
def _row(session,identifier):return session.execute(text('SELECT * FROM agent_prompt_imports WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):
    value=dict(row);value['prompt_ids']=json.loads(value.pop('prompt_ids_json'));value['revision_counts']=json.loads(value.pop('revision_counts_json'))
    return Receipt.model_validate(value)
def lookup(identifier,session):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    row=_row(session,identifier)
    if not row:raise HTTPException(404,'Potvrzení nebylo nalezeno.')
    return _view(row)
def import_prompts(data:ImportInput,session):
    digest=sha256(canonical(data.bundle)).hexdigest();session.execute(text('BEGIN IMMEDIATE'));old=_row(session,data.request_id)
    if old:
        if old['bundle_sha256']!=digest:raise HTTPException(409,'Identifikátor již patří jinému importu.')
        result=_view(old);session.commit();return result
    if session.execute(text('SELECT count(*) FROM agent_prompt_imports')).scalar_one()>=MAX_RECEIPTS:raise HTTPException(409,'Historie importů je plná.')
    ids=import_bundle_locked(data.bundle,session);counts=[len(p.revisions) for p in data.bundle.prompts]
    session.flush()
    session.execute(text('''INSERT INTO agent_prompt_imports(id,bundle_sha256,prompt_ids_json,revision_counts_json,total_revisions,created_at)
        VALUES(:id,:hash,:ids,:counts,:total,:stamp)'''),{'id':data.request_id,'hash':digest,'ids':json.dumps(ids,separators=(',',':')),
        'counts':json.dumps(counts,separators=(',',':')),'total':sum(counts),'stamp':timestamp(datetime.now(timezone.utc).isoformat())})
    result=_view(_row(session,data.request_id));session.commit();return result

def export(format,offset,expected_hash,session):
    if offset and expected_hash is None:raise HTTPException(422,'Od další části uveďte otisk první části.')
    response=export_transfer(session) if format=='json' else export_transfer_parts(session)
    payload=response.body
    if len(payload)>MAX_EXPORT:raise HTTPException(409,'Export je příliš velký.')
    digest=sha256(payload).hexdigest()
    if expected_hash is not None and expected_hash!=digest:raise HTTPException(409,'Knihovna se změnila. Začněte export znovu.')
    if offset>len(payload):raise HTTPException(416,'Posun je mimo export.')
    data=payload[offset:offset+CHUNK];end=offset+len(data)
    return ExportChunk(format=format,offset=offset,total_bytes=len(payload),sha256=digest,base64=base64.b64encode(data).decode('ascii'),next_offset=end if end<len(payload) else None)

def validate_backup(db):
    rows=db.execute('SELECT * FROM agent_prompt_imports LIMIT ?', (MAX_RECEIPTS+1,)).fetchall()
    if len(rows)>MAX_RECEIPTS:raise ValueError('Too many imports')
    for row in rows:
        item=_view(row)
        if json.dumps(item.prompt_ids,separators=(',',':'))!=row['prompt_ids_json'] or json.dumps(item.revision_counts,separators=(',',':'))!=row['revision_counts_json']:raise ValueError('Noncanonical receipt')
        for prompt_id,count in zip(item.prompt_ids,item.revision_counts):
            existing=db.execute('SELECT sequence,origin FROM prompt_revisions WHERE template_id=? AND sequence<=? ORDER BY sequence',(prompt_id,count)).fetchall()
            if [(x['sequence'],x['origin']) for x in existing]!=[(i,'imported') for i in range(1,count+1)]:raise ValueError('Missing imported revisions')
