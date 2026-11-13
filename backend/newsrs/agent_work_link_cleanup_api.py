"""Local review and policy endpoints for music work-link cleanup proposals."""
from fastapi import APIRouter,Depends,Query,Response
from sqlalchemy import text
from sqlalchemy.orm import Session
from newsrs import agent_work_link_cleanup as core
from newsrs.agent_feed_refresh import PolicyInput
from newsrs.feeds import session_for_request

router=APIRouter(prefix='/api/v1/agent-work-link-cleanup',tags=['agent-work-link-cleanup'])

@router.get('/settings')
def settings(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return core.policy(session)

@router.put('/settings')
def set_settings(data:PolicyInput,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return core.set_policy(data.mode,data.expected_revision,session)

@router.get('/requests',response_model=list[core.Receipt])
def pending(response:Response,limit:int=Query(default=100,ge=1,le=100),session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));core._expire(session)
    rows=session.execute(text("SELECT * FROM agent_work_link_cleanup_requests WHERE status='pending' ORDER BY created_at DESC,id DESC LIMIT :limit"),{'limit':limit}).mappings()
    result=[core._view(row) for row in rows];session.commit();return result

@router.get('/requests/{identifier}',response_model=core.Receipt)
def read(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return core.read(identifier,session)

@router.post('/requests/{identifier}/accept',response_model=core.Receipt)
def accept(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return core.decide(identifier,True,session)

@router.post('/requests/{identifier}/reject',response_model=core.Receipt)
def reject(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return core.decide(identifier,False,session)
