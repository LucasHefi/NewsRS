"""Unregistered local dispatch for metadata-only credential change requests.

The key is received only during one-shot dispatch and never written to the
journal. Connecting this router requires separate authorization and review.
"""
import json
import base64
import binascii
import hashlib
import hmac
import os
import re
import secrets
from typing import Literal

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs import agent_provider_changes as journal, agent_provider_credential_context as context
from newsrs.agent_local_m3u import ui_port
from newsrs.agent_hls_status import _dataset_tag
from newsrs.credential_store import _valid_key
from newsrs.feeds import session_for_request
from newsrs.obs_hls_runtime import local_only
from newsrs.provider_credentials import Provider, _error
from newsrs.credential_store import CredentialError

router=APIRouter(prefix='/api/v1/agent-provider-changes',tags=['agent-provider-changes'])
MAX_BODY=8192


class PolicyInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    mode:Literal['review','direct']
    expected_revision:int=Field(ge=0,lt=2147483647)


class AttestationInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    dataset_tag:str=Field(pattern=r'^[0-9a-f]{64}$')
    challenge:str=Field(pattern=r'^[0-9a-f]{64}$')


def _bridge_secret() -> bytes:
    secret=os.environ.get('NEWSRS_PROVIDER_BRIDGE_SECRET','')
    if (not re.fullmatch(r'[A-Za-z0-9_-]{43}',secret)
            or any(name.startswith('NEWSRS_AGENT_') and name.endswith('_TOKEN') and re.fullmatch(r'[A-Za-z0-9_-]{43}',value) and hmac.compare_digest(secret,value)
                   for name,value in os.environ.items())):
        raise HTTPException(503,'Ověření místního předání klíče není nastavené.')
    return secret.encode('ascii')


def _attestation(dataset_tag:str,challenge:str) -> str:
    payload=b'newsrs-provider-bridge-v1\0'+dataset_tag.encode('ascii')+b'\0'+challenge.encode('ascii')
    return hmac.new(_bridge_secret(),payload,hashlib.sha256).hexdigest()


def _sealed_key(identifier:str,key:str|None) -> str|None:
    if key is None:return None
    cipher=AESGCM(hashlib.sha256(b'newsrs-provider-encryption-v1\0'+_bridge_secret()).digest())
    iv=secrets.token_bytes(12)
    return base64.b64encode(iv+cipher.encrypt(iv,key.encode('ascii'),identifier.encode('ascii'))).decode('ascii')


def _open_key(identifier:str,sealed:str|None) -> str|None:
    if sealed is None:return None
    try:
        raw=base64.b64decode(sealed.encode('ascii'),validate=True)
        if not 29<=len(raw)<=4124:raise ValueError
        cipher=AESGCM(hashlib.sha256(b'newsrs-provider-encryption-v1\0'+_bridge_secret()).digest())
        value=cipher.decrypt(raw[:12],raw[12:],identifier.encode('ascii')).decode('ascii')
        if not _valid_key(value):raise ValueError
        return value
    except (ValueError,UnicodeError,InvalidTag,binascii.Error):
        raise HTTPException(400,'Neplatné předání.') from None


@router.post('/attest')
def attest(data:AttestationInput,request:Request,response:Response):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Místní datová sada se změnila.')
    result=_attestation(data.dataset_tag,data.challenge)
    if data.dataset_tag!=_dataset_tag():raise HTTPException(409,'Místní datová sada se změnila.')
    return {'proof':result}


@router.get('/context/{provider}',response_model=context.Context)
def current(provider:Provider,response:Response):
    response.headers['Cache-Control']='private, no-store'
    try:return context.snapshot(provider)
    except CredentialError as exc:raise _error(exc) from None


async def _parse_body(request:Request,fields:set[str]):
    if request.headers.get('content-type','').split(';',1)[0].strip().lower()!='application/json':
        raise HTTPException(400,'Neplatné předání.')
    raw=bytearray()
    async for block in request.stream():
        raw.extend(block)
        if len(raw)>MAX_BODY: raise HTTPException(413,'Neplatné předání.')
    try:
        def unique(pairs):
            result={}
            for name,value in pairs:
                if name in result: raise ValueError
                result[name]=value
            return result
        data=json.loads(raw,object_pairs_hook=unique)
        if not isinstance(data,dict) or set(data)!=fields: raise ValueError
        return data
    except (ValueError,UnicodeError,RecursionError):
        raise HTTPException(400,'Neplatné předání.') from None


async def _body(request:Request):
    data=await _parse_body(request,{'nonce','sealed_key'})
    if not isinstance(data['nonce'],str) or (data['sealed_key'] is not None and not isinstance(data['sealed_key'],str)):
        raise HTTPException(400,'Neplatné předání.')
    return data


async def save_body(request:Request):
    data=await _parse_body(request,{'key'})
    if not isinstance(data['key'],str): raise HTTPException(400,'Neplatné předání.')
    return data


async def proposal_body(request:Request):
    data=await _parse_body(request,{'request_id','provider','action','expected_identity'})
    try:return journal.Proposal.model_validate(data)
    except ValueError:raise HTTPException(422,'Neplatná žádost.') from None


@router.get('/settings/{action}')
def settings(action:journal.Action,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';return journal.policy(session,action)


@router.put('/settings/{action}')
def change_settings(action:journal.Action,data:PolicyInput,session:Session=Depends(session_for_request)):
    return journal.set_policy(action,data.mode,data.expected_revision,session)


@router.get('/requests',response_model=list[journal.Review])
def requests(response:Response,status:Literal['pending','approved']='pending',limit:int=Query(default=100,ge=1,le=100),
             session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store';session.execute(text('BEGIN IMMEDIATE'));journal.expire(session)
    rows=session.execute(text('SELECT * FROM agent_provider_change_requests WHERE status=:status ORDER BY created_at,id LIMIT :limit'),
                         {'status':status,'limit':limit}).mappings()
    result=[journal._view(row) for row in rows];session.commit();return result


@router.get('/requests/{identifier}',response_model=journal.Review)
def get_request(identifier:str,response:Response,session:Session=Depends(session_for_request)):
    response.headers['Cache-Control']='private, no-store'
    return journal.lookup(identifier,session)


@router.post('/requests/{identifier}/accept',response_model=journal.Review)
def accept(identifier:str,session:Session=Depends(session_for_request)):
    review=journal.lookup(identifier,session)
    try:observed=context.snapshot(review.proposal.provider)
    except CredentialError as exc:raise _error(exc) from None
    if observed.identity!=review.proposal.expected_identity: raise HTTPException(409,'Stav klíčenky se změnil.')
    return journal.decide(identifier,True,session)


@router.post('/requests/{identifier}/reject',response_model=journal.Review)
def reject(identifier:str,session:Session=Depends(session_for_request)):
    return journal.decide(identifier,False,session)


@router.post('/requests/{identifier}/dispatch',response_model=journal.Review)
def dispatch(identifier:str,request:Request,response:Response,data:dict=Depends(_body),session:Session=Depends(session_for_request)):
    local_only(request);response.headers['Cache-Control']='private, no-store'
    key=_open_key(identifier,data['sealed_key'])
    review,claimed=journal.take(identifier,data['nonce'],session)
    if not claimed:return review
    try:
        outcome=context.apply_if_current(review.proposal.provider,review.proposal.expected_identity,review.proposal.action,key)
    except Exception:
        # Store failures can follow a side effect; neither exception nor key is returned.
        outcome=None
    return journal.finish(identifier,outcome,session)


def verify_bridge():
    """Authenticate a currently reachable UI without sending a provider key."""
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,
                          timeout=httpx.Timeout(5,connect=2)) as client:
            with client.stream('GET','/auth/status',headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity'
                        or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json'):
                    raise ValueError
                body=bytearray()
                for block in response.iter_raw():
                    body.extend(block)
                    if len(body)>1024:raise ValueError
            status=json.loads(body)
            if not isinstance(status,dict) or set(status)!={'enabled'} or status['enabled'] is not False:raise ValueError
            dataset=_dataset_tag();challenge=secrets.token_hex(32);expected=_attestation(dataset,challenge)
            with client.stream('POST','/api/v1/agent-provider-changes/attest',json={'dataset_tag':dataset,'challenge':challenge},
                               headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code!=200 or response.headers.get('content-encoding','identity').lower()!='identity'
                        or response.headers.get('content-type','').split(';',1)[0].lower()!='application/json'):
                    raise ValueError
                body=bytearray()
                for block in response.iter_raw():
                    body.extend(block)
                    if len(body)>1024:raise ValueError
            proof=json.loads(body)
            if (not isinstance(proof,dict) or set(proof)!={'proof'} or not isinstance(proof['proof'],str)
                    or not hmac.compare_digest(proof['proof'],expected) or dataset!=_dataset_tag()):raise ValueError
    except (httpx.HTTPError,httpx.StreamError,ValueError,TypeError,UnicodeError,RecursionError,OSError):
        raise HTTPException(503,'Přímé předání klíče vyžaduje dostupné místní UI bez zvláštního přihlášení.') from None


def execute(identifier:str,key:str|None,session:Session) -> journal.Review:
    """Claim once and forward the key in memory; never persist or return it."""
    existing=journal.lookup(identifier,session)
    if ((existing.proposal.action=='save' and not _valid_key(key))
            or (existing.proposal.action=='delete' and key is not None)):
        raise HTTPException(422,'Neplatné předání klíče.')
    if existing.status!='approved':return existing
    # A protected UI requires a browser cookie and cannot accept this direct
    # secret-bearing dispatch. Detect it before claiming the one-shot request.
    verify_bridge()
    sealed=_sealed_key(identifier,key)
    receipt,nonce=journal.claim(identifier,session)
    if nonce is None:return receipt
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,
                          timeout=httpx.Timeout(50,connect=2)) as client:
            with client.stream('POST',f'/api/v1/agent-provider-changes/requests/{identifier}/dispatch',
                               json={'nonce':nonce,'sealed_key':sealed},headers={'Accept-Encoding':'identity'}):pass
    except (httpx.HTTPError,ValueError,OSError):
        pass
    return journal.lookup(identifier,session)
