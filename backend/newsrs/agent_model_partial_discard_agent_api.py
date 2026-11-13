"""Scoped agent router for partial model discard."""
from fastapi import APIRouter,Depends,Request,Response
from sqlalchemy.orm import Session

from newsrs import agent_model_partial_discard as journal,agent_model_partial_discard_api as local,agent_model_partials_context as partials
from newsrs.feeds import session_for_request
from newsrs.models_api import ModelId

router=APIRouter(prefix='/api/v1/model-partial-discard',tags=['model-partial-discard'])


def read_permission(request:Request):
    from newsrs.agent_audio_api import _authorized
    _authorized(request,'model_partial_read')


def discard_permission(request:Request):
    from newsrs.agent_audio_api import _authorized
    _authorized(request,'model_partial_discard')


@router.get('/context/{model}',response_model=partials.Context,dependencies=[Depends(read_permission)])
def context(model:ModelId,response:Response):
    response.headers['Cache-Control']='private, no-store';return local.context(model)


@router.get('/policy',dependencies=[Depends(read_permission)])
def policy(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.policy(session)


@router.get('/requests/{identifier}',response_model=journal.Review,dependencies=[Depends(read_permission)])
def lookup(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.lookup(identifier,session)


@router.post('/requests',response_model=journal.Review,dependencies=[Depends(discard_permission)])
def submit(data:journal.Proposal,session:Session=Depends(session_for_request)):
    return journal.submit(data,session)


@router.post('/requests/{identifier}/execute',response_model=journal.Review,dependencies=[Depends(discard_permission)])
def execute(identifier:str,session:Session=Depends(session_for_request)):
    return local.execute(identifier,session)
