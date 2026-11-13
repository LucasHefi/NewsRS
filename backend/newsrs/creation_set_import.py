"""Atomic import of archival creation sets as new, independently editable copies."""
from datetime import datetime,timezone
from hashlib import sha256
import json

from fastapi import APIRouter,Depends,HTTPException,Request,Response
from pydantic import BaseModel,ConfigDict,field_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.alert_history import timestamp
from newsrs.creation_set_export import Export,parse_import_body,validate_archive
from newsrs.creation_sets import SetContent
from newsrs.feeds import session_for_request
from newsrs.models import CreationSet,CreationSetRevision,MusicStyle,MusicStyleRevision,PromptRevision,PromptTemplate
from newsrs.music_styles import StyleContent,canonical_id

router=APIRouter(prefix='/api/v1/creation-sets',tags=['creation-sets'])
MAX_RECEIPTS=100000

class ImportRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_id:str
    archive:dict
    _id=field_validator('request_id')(canonical_id)

class ImportReceipt(BaseModel):
    id:str
    archive_sha256:str
    prompt_revision_id:str
    style_revision_id:str
    set_revision_id:str
    created_at:str
    archive:Export

class ImportOrigin(ImportReceipt):
    queried_revision_id:str
    local_set_id:str

def canonical(archive:Export)->str:
    return json.dumps(archive.model_dump(mode='json'),ensure_ascii=True,sort_keys=True,separators=(',',':'))

def _row(session,identifier):
    return session.execute(text('SELECT * FROM creation_set_imports WHERE id=:id'),{'id':identifier}).mappings().one_or_none()

def _view(row):
    return ImportReceipt(id=row['id'],archive_sha256=row['archive_sha256'],
        prompt_revision_id=row['prompt_revision_id'],style_revision_id=row['style_revision_id'],
        set_revision_id=row['set_revision_id'],created_at=row['created_at'],
        archive=Export.model_validate_json(row['archive_json']))

def lookup(identifier,session):
    try:canonical_id(identifier)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    row=_row(session,identifier)
    if row is None:raise HTTPException(404,'Potvrzení importu nebylo nalezeno.')
    return _view(row)

def import_archive(data:ImportRequest,session:Session)->ImportReceipt:
    archive=validate_archive(data.archive);encoded=canonical(archive);digest=sha256(encoded.encode('ascii')).hexdigest()
    if len(encoded)>262144:raise HTTPException(422,'Archiv sady je příliš velký.')
    session.execute(text('BEGIN IMMEDIATE'))
    old=_row(session,data.request_id)
    if old:
        if old['archive_sha256']!=digest or old['archive_json']!=encoded:
            raise HTTPException(409,'Identifikátor již patří jinému importu.')
        result=_view(old);session.commit();return result
    if session.execute(text('SELECT count(*) FROM creation_set_imports')).scalar_one()>=MAX_RECEIPTS:
        raise HTTPException(409,'Historie importů je plná.')
    prompt=PromptTemplate(name=archive.prompt.current_name,enabled=archive.prompt.current_enabled)
    session.add(prompt);session.flush()
    prompt_revision=PromptRevision(template_id=prompt.id,sequence=1,instruction=archive.prompt.instruction,origin='imported')
    style=MusicStyle();session.add_all([prompt_revision,style]);session.flush()
    style_revision=MusicStyleRevision(style_id=style.id,sequence=1,**{k:getattr(archive.style,k) for k in StyleContent.model_fields})
    session.add(style_revision);session.flush()
    item=CreationSet();session.add(item);session.flush()
    content={k:getattr(archive.set,k) for k in SetContent.model_fields}
    content.update(prompt_revision_id=prompt_revision.id,style_revision_id=style_revision.id)
    revision=CreationSetRevision(set_id=item.id,sequence=1,**content);session.add(revision);session.flush()
    session.execute(text('''INSERT INTO creation_set_imports
        (id,archive_sha256,archive_json,prompt_revision_id,style_revision_id,set_revision_id,created_at)
        VALUES(:id,:digest,:archive,:prompt,:style,:item,:created)'''),
        {'id':data.request_id,'digest':digest,'archive':encoded,'prompt':prompt_revision.id,
         'style':style_revision.id,'item':revision.id,'created':timestamp(datetime.now(timezone.utc).isoformat())})
    result=_view(_row(session,data.request_id));session.commit();return result

@router.post('/import',response_model=ImportReceipt)
async def import_set(request:Request,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return import_archive(await parse_import_body(request,ImportRequest),session)

@router.get('/imports/{request_id}',response_model=ImportReceipt)
def get_import(request_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return lookup(request_id,session)

@router.get('/revisions/{revision_id}/import-origin',response_model=ImportOrigin)
def get_import_origin(revision_id:str,response:Response,session:Session=Depends(session_for_request)):
    try:canonical_id(revision_id)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None
    row=session.execute(text('''SELECT imports.*, chosen.set_id AS local_set_id
        FROM creation_set_revisions chosen
        JOIN creation_set_revisions initial ON initial.set_id=chosen.set_id AND initial.sequence=1
        JOIN creation_set_imports imports ON imports.set_revision_id=initial.id
        WHERE chosen.id=:id'''),{'id':revision_id}).mappings().one_or_none()
    if row is None:raise HTTPException(404,'Importní původ této verze nebyl nalezen.')
    response.headers['Cache-Control']='private, no-store'
    return ImportOrigin(**_view(row).model_dump(),queried_revision_id=revision_id,local_set_id=row['local_set_id'])

def validate_backup(db):
    rows=db.execute('SELECT * FROM creation_set_imports LIMIT ?', (MAX_RECEIPTS+1,)).fetchall()
    if len(rows)>MAX_RECEIPTS:raise ValueError('Too many import receipts')
    for row in rows:
        receipt=_view(row);canonical_id(receipt.id)
        for identifier in (receipt.prompt_revision_id,receipt.style_revision_id,receipt.set_revision_id):canonical_id(identifier)
        if timestamp(receipt.created_at)!=receipt.created_at:raise ValueError('Invalid time')
        try:archive=validate_archive(json.loads(row['archive_json']))
        except HTTPException:raise ValueError('Invalid archive') from None
        if canonical(archive)!=row['archive_json'] or sha256(row['archive_json'].encode('ascii')).hexdigest()!=receipt.archive_sha256:
            raise ValueError('Invalid archive digest')
        prompt=db.execute('SELECT * FROM prompt_revisions WHERE id=?',(receipt.prompt_revision_id,)).fetchone()
        style=db.execute('SELECT * FROM music_style_revisions WHERE id=?',(receipt.style_revision_id,)).fetchone()
        item=db.execute('SELECT * FROM creation_set_revisions WHERE id=?',(receipt.set_revision_id,)).fetchone()
        if not prompt or not style or not item or prompt['origin']!='imported' or prompt['sequence']!=1 or style['sequence']!=1 or item['sequence']!=1:
            raise ValueError('Missing imported revisions')
        if prompt['instruction']!=archive.prompt.instruction or any(style[k]!=getattr(archive.style,k) for k in StyleContent.model_fields):
            raise ValueError('Imported inputs do not match')
        if item['prompt_revision_id']!=prompt['id'] or item['style_revision_id']!=style['id']:
            raise ValueError('Imported links do not match')
        if any(item[k]!=getattr(archive.set,k) for k in SetContent.model_fields if k not in ('prompt_revision_id','style_revision_id')):
            raise ValueError('Imported set does not match')
