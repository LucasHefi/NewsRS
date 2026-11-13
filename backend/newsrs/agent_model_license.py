"""Agent proposals; only the local user can acknowledge model terms."""
import time
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from newsrs import acestep_catalog, model_catalog
from newsrs.feeds import session_for_request
from newsrs.models import ModelLicenseAcknowledgment
from newsrs.music_styles import canonical_id
from newsrs.obs_video_apply import _local

router=APIRouter(prefix='/api/v1/agent-model-license',tags=['agent-model-license'])
MAX_REQUESTS=10000
MAX_PENDING=100
Family=Literal['yue2','acestep']

def terms(family):
    if family=='yue2':return {'repository':model_catalog.REPOSITORY,'revision':model_catalog.REVISION,'license_id':'cc-by-nc-4.0','license_url':model_catalog.LICENSE_URL}
    if family=='acestep':return {'repository':acestep_catalog.REPOSITORY,'revision':acestep_catalog.REVISION,'license_id':acestep_catalog.LICENSE_ID,'license_url':acestep_catalog.LICENSE_URL}
    raise ValueError('Invalid family')

class Proposal(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    request_id:str
    model_family:Family
    expected_revision:str=Field(pattern=r'^[0-9a-f]{40}$')
    _id=field_validator('request_id')(canonical_id)

class Receipt(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True,allow_inf_nan=False)
    id:str
    model_family:Family
    repository:str=Field(min_length=1,max_length=120)
    revision:str=Field(pattern=r'^[0-9a-f]{40}$')
    license_id:str=Field(min_length=1,max_length=32)
    license_url:str=Field(min_length=1,max_length=500)
    status:Literal['pending','completed','rejected']
    acknowledgment_id:str|None
    created_at:float=Field(ge=0)
    resolved_at:float|None=Field(ge=0)
    _id=field_validator('id')(canonical_id)
    @field_validator('acknowledgment_id')
    @classmethod
    def ack_id(cls,value):return canonical_id(value) if value is not None else None
    @model_validator(mode='after')
    def coherent(self):
        if (self.resolved_at is None)!=(self.status=='pending') or (self.resolved_at is not None and self.resolved_at<self.created_at):raise ValueError('Invalid resolution')
        if (self.acknowledgment_id is not None)!=(self.status=='completed'):raise ValueError('Invalid acknowledgement')
        repository,license_id,filename=((model_catalog.REPOSITORY,'cc-by-nc-4.0','LICENSE') if self.model_family=='yue2' else (acestep_catalog.REPOSITORY,acestep_catalog.LICENSE_ID,'README.md'))
        if (self.repository,self.license_id,self.license_url)!=(repository,license_id,f'https://huggingface.co/{repository}/blob/{self.revision}/{filename}'):raise ValueError('Invalid terms')
        return self

class Confirm(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    acknowledged:Literal[True]
    @field_validator('acknowledged',mode='before')
    @classmethod
    def explicit_boolean(cls,value):
        if value is not True:raise ValueError('Explicit acknowledgement required')
        return value

def _id(value):
    try:return canonical_id(value)
    except ValueError:raise HTTPException(422,'Neplatný identifikátor.') from None

def _row(session,identifier):return session.execute(text('SELECT * FROM agent_model_license_requests WHERE id=:id'),{'id':identifier}).mappings().one_or_none()
def _view(row):return Receipt.model_validate(dict(row))

def lookup(identifier,session):
    row=_row(session,_id(identifier))
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    return _view(row)

def propose(data,session):
    expected=terms(data.model_family)
    session.execute(text('BEGIN IMMEDIATE'));old=_row(session,data.request_id)
    if old is not None:
        if (old['model_family'],old['revision'])!=(data.model_family,data.expected_revision):raise HTTPException(409,'Identifikátor patří jiné žádosti.')
        result=_view(old);session.commit();return result
    if data.expected_revision!=expected['revision']:raise HTTPException(409,'Podmínky se změnily; načtěte je znovu.')
    counts=session.execute(text("SELECT count(*) total,sum(CASE WHEN status='pending' THEN 1 ELSE 0 END) pending FROM agent_model_license_requests")).mappings().one()
    if counts['total']>=MAX_REQUESTS or (counts['pending'] or 0)>=MAX_PENDING:raise HTTPException(409,'Seznam žádostí je plný.')
    session.execute(text('''INSERT INTO agent_model_license_requests(id,model_family,repository,revision,license_id,license_url,status,created_at)
        VALUES(:id,:family,:repository,:revision,:license_id,:license_url,'pending',:now)'''),{'id':data.request_id,'family':data.model_family,**expected,'now':time.time()})
    result=_view(_row(session,data.request_id));session.commit();return result

def validate_backup(db):
    rows=db.execute('SELECT * FROM agent_model_license_requests LIMIT ?', (MAX_REQUESTS+1,)).fetchall()
    if len(rows)>MAX_REQUESTS or sum(row['status']=='pending' for row in rows)>MAX_PENDING:raise ValueError('Too many requests')
    for row in rows:
        receipt=_view(row)
        if receipt.acknowledgment_id is not None:
            ack=db.execute('SELECT repository,revision,license_id,license_url FROM model_license_acknowledgments WHERE id=?',(receipt.acknowledgment_id,)).fetchone()
            if ack is None or tuple(ack)!=(receipt.repository,receipt.revision,receipt.license_id,receipt.license_url):raise ValueError('Invalid acknowledgement link')

@router.get('/requests',response_model=list[Receipt])
def list_pending(request:Request,response:Response,session:Session=Depends(session_for_request)):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return [_view(row) for row in session.execute(text("SELECT * FROM agent_model_license_requests WHERE status='pending' ORDER BY created_at,id LIMIT :limit"),{'limit':MAX_PENDING}).mappings()]

@router.get('/requests/{identifier}',response_model=Receipt)
def request_detail(identifier:str,request:Request,response:Response,session:Session=Depends(session_for_request)):
    _local(request);response.headers['Cache-Control']='private, no-store'
    return lookup(identifier,session)

@router.post('/requests/{identifier}/accept',response_model=Receipt)
def accept(identifier:str,data:Confirm,request:Request,response:Response,session:Session=Depends(session_for_request)):
    _local(request);response.headers['Cache-Control']='private, no-store'
    session.execute(text('BEGIN IMMEDIATE'));row=_row(session,_id(identifier))
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='completed':result=_view(row);session.commit();return result
    if row['status']!='pending' or any(row[key]!=value for key,value in terms(row['model_family']).items()):raise HTTPException(409,'Žádost nebo podmínky se změnily.')
    ack=session.scalar(select(ModelLicenseAcknowledgment).where(ModelLicenseAcknowledgment.repository==row['repository'],ModelLicenseAcknowledgment.revision==row['revision'],ModelLicenseAcknowledgment.license_id==row['license_id']))
    if ack is None:
        ack=ModelLicenseAcknowledgment(repository=row['repository'],revision=row['revision'],license_id=row['license_id'],license_url=row['license_url']);session.add(ack);session.flush()
    elif ack.license_url!=row['license_url']:raise HTTPException(409,'Uložené podmínky neodpovídají žádosti.')
    session.execute(text("UPDATE agent_model_license_requests SET status='completed',acknowledgment_id=:ack,resolved_at=MAX(:now,created_at) WHERE id=:id"),{'ack':ack.id,'now':time.time(),'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result

@router.post('/requests/{identifier}/reject',response_model=Receipt)
def reject(identifier:str,request:Request,response:Response,session:Session=Depends(session_for_request)):
    _local(request);response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));row=_row(session,_id(identifier))
    if row is None:raise HTTPException(404,'Žádost nebyla nalezena.')
    if row['status']=='rejected':result=_view(row);session.commit();return result
    if row['status']!='pending':raise HTTPException(409,'Žádost již byla vyřízena.')
    session.execute(text("UPDATE agent_model_license_requests SET status='rejected',resolved_at=MAX(:now,created_at) WHERE id=:id"),{'now':time.time(),'id':identifier})
    result=_view(_row(session,identifier));session.commit();return result
