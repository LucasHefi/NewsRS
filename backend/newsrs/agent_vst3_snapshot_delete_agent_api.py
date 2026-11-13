"""Scoped agent interface for reviewing and removing temporary snapshots."""
from fastapi import APIRouter,Depends,Request,Response
from sqlalchemy.orm import Session
from newsrs import agent_vst3_snapshot_delete as journal,agent_vst3_snapshot_delete_api as local,agent_vst3_snapshot_context as snapshot
from newsrs.feeds import session_for_request

router=APIRouter(prefix='/api/v1/vst3-snapshot-delete',tags=['vst3-snapshot-delete'])

def read_permission(request:Request):
    from newsrs.agent_audio_api import _authorized
    _authorized(request,'vst3_snapshot_read')

def delete_permission(request:Request):
    from newsrs.agent_audio_api import _authorized
    _authorized(request,'vst3_snapshot_delete')

@router.post('/context',response_model=snapshot.Context,dependencies=[Depends(read_permission)])
def context(data:snapshot.SnapshotInput,response:Response):
    response.headers['Cache-Control']='private, no-store';return snapshot.call(data)

@router.get('/policy',dependencies=[Depends(read_permission)])
def policy(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.policy(session)

@router.get('/requests/{identifier}',response_model=journal.Review,dependencies=[Depends(read_permission)])
def lookup(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.lookup(identifier,session)

@router.post('/requests',response_model=journal.Review,dependencies=[Depends(delete_permission)])
def submit(data:journal.Proposal,session:Session=Depends(session_for_request)):
    return journal.submit(data,session)

@router.post('/requests/{identifier}/execute',response_model=journal.Review,dependencies=[Depends(delete_permission)])
def execute(identifier:str,session:Session=Depends(session_for_request)):
    return local.execute(identifier,session)
