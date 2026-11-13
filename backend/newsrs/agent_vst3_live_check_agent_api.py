"""scoped agent endpoints for live VST3 checks."""
from fastapi import APIRouter,Depends,Request,Response
from sqlalchemy.orm import Session
from newsrs import agent_vst3_live_check as journal
from newsrs.feeds import session_for_request
router=APIRouter(prefix='/api/v1/vst3-live-check',tags=['vst3-live-check'])

def read_permission(request:Request):
    from newsrs.agent_audio_api import _authorized
    _authorized(request,'vst3_live_check_read')
def execute_permission(request:Request):
    from newsrs.agent_audio_api import _authorized
    _authorized(request,'vst3_live_check_execute')

@router.get('/policy',dependencies=[Depends(read_permission)])
def policy(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.policy(session)
@router.get('/requests/{identifier}',response_model=journal.Review,dependencies=[Depends(read_permission)])
def lookup(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.lookup(identifier,session)
@router.post('/requests',response_model=journal.Review,dependencies=[Depends(execute_permission)])
def submit(data:journal.Proposal,session:Session=Depends(session_for_request)):
    return journal.submit(data,session)
@router.post('/requests/{identifier}/execute',response_model=journal.Review,dependencies=[Depends(execute_permission)])
def execute(identifier:str,session:Session=Depends(session_for_request)):
    return journal.execute(identifier,session)
