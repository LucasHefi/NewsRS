"""Scoped agent router for manual transfer cancellation."""
from fastapi import APIRouter,Depends,Request,Response
from sqlalchemy.orm import Session

from newsrs import agent_manual_model_transfer as transfer,agent_manual_transfer_cancel as journal,agent_manual_transfer_cancel_api as local
from newsrs.feeds import session_for_request

router=APIRouter(prefix='/api/v1/manual-transfer-cancel',tags=['manual-transfer-cancel'])


def read_permission(request:Request):
    from newsrs.agent_audio_api import _authorized
    _authorized(request,'manual_transfer_read')


def cancel_permission(request:Request):
    from newsrs.agent_audio_api import _authorized
    _authorized(request,'manual_transfer_cancel')


@router.get('/context',response_model=transfer.Context,dependencies=[Depends(read_permission)])
def context(response:Response):
    response.headers['Cache-Control']='private, no-store';return local.context()


@router.get('/policy',dependencies=[Depends(read_permission)])
def policy(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.policy(session)


@router.get('/requests/{identifier}',response_model=journal.Review,dependencies=[Depends(read_permission)])
def lookup(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.lookup(identifier,session)


@router.post('/requests',response_model=journal.Review,dependencies=[Depends(cancel_permission)])
def submit(data:journal.Proposal,session:Session=Depends(session_for_request)):
    return journal.submit(data,session)


@router.post('/requests/{identifier}/execute',response_model=journal.Review,dependencies=[Depends(cancel_permission)])
def execute(identifier:str,session:Session=Depends(session_for_request)):
    return local.execute(identifier,session)
