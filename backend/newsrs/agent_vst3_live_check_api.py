"""local review endpoints for live VST3 checks."""
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs import agent_vst3_live_check as journal
from newsrs.feeds import session_for_request

router=APIRouter(prefix='/api/v1/agent-vst3-live-check',tags=['agent-vst3-live-check'])
class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)

@router.get('/settings')
def settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.policy(session)

@router.put('/settings')
def update_settings(data:PolicyInput,session:Session=Depends(session_for_request)):
    return journal.set_policy(data.mode,data.expected_revision,session)

@router.get('/requests',response_model=list[journal.Review])
def requests(response:Response,status:Literal['pending','approved']='pending',limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));journal.expire(session)
    rows=session.execute(text('SELECT * FROM agent_vst3_live_check_requests WHERE status=:status ORDER BY created_at,id LIMIT :limit'),{'status':status,'limit':limit}).mappings()
    result=[journal._view(row) for row in rows];session.commit();return result

@router.get('/requests/{identifier}',response_model=journal.Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return journal.lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=journal.Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    return journal.decide(identifier,True,session)

@router.post('/requests/{identifier}/reject',response_model=journal.Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    return journal.decide(identifier,False,session)
