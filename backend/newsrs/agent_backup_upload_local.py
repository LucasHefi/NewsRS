"""Local status and cancellation of agent backup uploads."""
from fastapi import APIRouter,Depends,Response
from sqlalchemy.orm import Session
from newsrs import agent_backup_upload,agent_backup_upload_evidence
from newsrs.feeds import session_for_request

router=APIRouter(prefix='/api/v1/backups/agent-uploads',tags=['agent-backup-uploads'])

@router.get('',response_model=agent_backup_upload.OpenUploads)
def uploads(response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.list_open(session)

@router.get('/{identifier}',response_model=agent_backup_upload.Receipt)
def read(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.read(session,identifier)

@router.get('/{identifier}/evidence',response_model=agent_backup_upload_evidence.Evidence)
def evidence(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload_evidence.inspect(session,identifier)

@router.post('/{identifier}/cancel',response_model=agent_backup_upload.Receipt)
def cancel(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return agent_backup_upload.cancel(session,identifier)
