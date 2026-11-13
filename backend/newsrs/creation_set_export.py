"""Read-only archival export of a concrete creation-set revision and its inputs."""
from datetime import datetime,timezone
import json
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Request,Response
from pydantic import BaseModel,ConfigDict,Field,ValidationError,field_validator,model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs.creation_sets import SetView,_id_or_422
from newsrs.feeds import session_for_request
from newsrs.models import CreationSetRevision,PromptRevision,PromptTemplate,MusicStyleRevision
from newsrs.music_styles import StyleRevisionView,canonical_id
from newsrs.prompts import clean_text
from newsrs.prompt_transfer import _unique_pairs

router=APIRouter(prefix='/api/v1/creation-sets',tags=['creation-sets'])

class PromptSnapshot(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    template_id:str
    revision_id:str
    sequence:int=Field(ge=1)
    instruction:str=Field(min_length=1,max_length=12000)
    origin:Literal['local','imported']
    created_at:datetime
    # Prompt names are mutable metadata; this is not necessarily the historical name.
    current_name:str=Field(min_length=1,max_length=160)
    current_enabled:bool
    _ids=field_validator('template_id','revision_id')(canonical_id)

class Export(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    format:Literal['newsrs-creation-set-revision']
    version:Literal[1]
    exported_at:datetime
    set:SetView
    prompt:PromptSnapshot
    style:StyleRevisionView
    @model_validator(mode='after')
    def check_links(self):
        if self.set.prompt_revision_id!=self.prompt.revision_id or self.set.style_revision_id!=self.style.id:
            raise ValueError('Exported revisions do not match')
        for identifier in (self.set.id,self.set.set_id,self.style.id,self.style.style_id):canonical_id(identifier)
        if self.set.sequence<1 or self.style.sequence<1:raise ValueError('Invalid sequence')
        if self.exported_at.tzinfo is None or self.exported_at.utcoffset() is None:raise ValueError('Time zone missing')
        return self

def make_export(set_id:str,revision_id:str,session:Session)->Export:
    identifier=_id_or_422(set_id);revision=_id_or_422(revision_id)
    session.execute(text('BEGIN'))
    row=session.get(CreationSetRevision,revision)
    if row is None or row.set_id!=identifier:raise HTTPException(404,'Verze sady nebyla nalezena.')
    prompt=session.get(PromptRevision,row.prompt_revision_id);style=session.get(MusicStyleRevision,row.style_revision_id)
    template=session.get(PromptTemplate,prompt.template_id) if prompt else None
    if prompt is None or style is None or template is None:raise HTTPException(409,'Podklady sady nejsou dostupné; ověřte integritu dat.')
    return Export(format='newsrs-creation-set-revision',version=1,exported_at=datetime.now(timezone.utc),
        set=SetView.model_validate(row),prompt=PromptSnapshot(template_id=template.id,revision_id=prompt.id,sequence=prompt.sequence,
        instruction=prompt.instruction,origin=prompt.origin,created_at=prompt.created_at,current_name=template.name,current_enabled=template.enabled),
        style=StyleRevisionView.model_validate(style))

class ImportPreview(BaseModel):
    model_config=ConfigDict(extra='forbid')
    archive:dict

async def parse_import_body(request:Request,model):
    raw=bytearray()
    async for part in request.stream():
        raw.extend(part)
        if len(raw)>262144:raise HTTPException(413,'Archiv sady je příliš velký.')
    try:
        value=json.loads(raw,object_pairs_hook=_unique_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Invalid number')))
        return model.model_validate(value)
    except (ValueError,TypeError,UnicodeError,RecursionError,ValidationError):
        raise HTTPException(422,'Archiv sady není platný.') from None

def validate_archive(archive:dict)->Export:
    try:
        encoded=json.dumps(archive,ensure_ascii=True,allow_nan=False,separators=(',',':'))
        if len(encoded)>262144:
            raise ValueError('Archive too large')
        result=Export.model_validate_json(encoded)
        # Validators normalize ordinary editor input. An archive must not silently
        # change its supposedly exact text when checked for future import.
        for section,fields in {'set':('name','description','lyric_style'),
                               'prompt':('instruction','current_name'),
                               'style':('name','description','instruction')}.items():
            source=archive[section];validated=getattr(result,section)
            if any(source.get(field)!=getattr(validated,field) for field in fields):
                raise ValueError('Archive text is not canonical')
        if any(clean_text(getattr(result.prompt,field))!=getattr(result.prompt,field)
               for field in ('instruction','current_name')):
            raise ValueError('Prompt text is not canonical')
    except (ValueError,TypeError,KeyError,ValidationError):
        raise HTTPException(422,'Archiv sady není platný nebo obsahuje neodpovídající podklady.') from None
    return result

@router.post('/import-preview',response_model=Export)
async def preview_import(request:Request,response:Response):
    """Validate an untrusted archival snapshot without creating or changing data."""
    response.headers['Cache-Control']='private, no-store'
    return validate_archive((await parse_import_body(request,ImportPreview)).archive)

@router.get('/{set_id}/revisions/{revision_id}/export',response_model=Export)
def export_revision(set_id:str,revision_id:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return make_export(set_id,revision_id,session)
