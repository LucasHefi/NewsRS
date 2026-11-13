"""Scoped check of key presence in the matching UI process; never return secrets."""
import time
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from newsrs.agent_hls_status import _dataset_tag
from newsrs.agent_local_m3u import ui_port
from newsrs.obs_video_apply import _local
from newsrs.provider_credentials import check_credential
from newsrs import agent_provider_credential_context
from newsrs.credential_store import CredentialError
from newsrs.provider_credentials import _error

Provider = Literal['openai', 'anthropic']
router = APIRouter(prefix='/api/v1/agent-provider-status', tags=['agent-provider-status'])

class BridgeInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    dataset_tag: str = Field(pattern=r'^[0-9a-f]{64}$')
    provider: Provider

class Status(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: Provider
    present: bool
    observed_at: float = Field(ge=0, allow_inf_nan=False)

@router.post('/bridge', response_model=Status)
def local_status(data: BridgeInput, request: Request, response: Response):
    _local(request)
    response.headers['Cache-Control'] = 'private, no-store'
    if data.dataset_tag != _dataset_tag():
        raise HTTPException(409, 'Místní datová sada se změnila.')
    result = check_credential(data.provider, response)
    if data.dataset_tag != _dataset_tag():
        raise HTTPException(409, 'Místní datová sada se změnila.')
    return Status(provider=data.provider, present=result['present'], observed_at=time.time())


@router.post('/context-bridge', response_model=agent_provider_credential_context.Context)
def local_context(data: BridgeInput, request: Request, response: Response):
    _local(request); response.headers['Cache-Control'] = 'private, no-store'
    if data.dataset_tag != _dataset_tag(): raise HTTPException(409, 'Místní datová sada se změnila.')
    try: result = agent_provider_credential_context.snapshot(data.provider)
    except CredentialError as exc: raise _error(exc) from None
    if data.dataset_tag != _dataset_tag(): raise HTTPException(409, 'Místní datová sada se změnila.')
    return result

def call(provider: Provider) -> Status:
    tag = _dataset_tag()
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}', trust_env=False, follow_redirects=False,
                          timeout=httpx.Timeout(60, connect=2)) as client:
            with client.stream('POST', '/api/v1/agent-provider-status/bridge',
                               json={'dataset_tag':tag,'provider':provider}, headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code != 200 or response.headers.get('content-encoding','identity').lower() != 'identity'
                    or response.headers.get('content-type','').split(';',1)[0].lower() != 'application/json'):
                    raise HTTPException(503, 'Stav klíčenky nelze ověřit; předchozí kontrola může ještě probíhat.')
                raw = bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw) > 4096: raise ValueError('Oversized response')
        result = TypeAdapter(Status).validate_json(bytes(raw))
        age = time.time() - result.observed_at
        if result.provider != provider or _dataset_tag() != tag or not -5 <= age <= 30: raise ValueError('Invalid observation')
        return result
    except (httpx.HTTPError, httpx.StreamError, ValueError, OSError):
        raise HTTPException(503, 'Stav klíčenky nelze ověřit; předchozí kontrola může ještě probíhat.') from None


def call_context(provider: Provider) -> agent_provider_credential_context.Context:
    tag = _dataset_tag()
    try:
        with httpx.Client(base_url=f'http://127.0.0.1:{ui_port()}',trust_env=False,follow_redirects=False,
                          timeout=httpx.Timeout(60,connect=2)) as client:
            with client.stream('POST','/api/v1/agent-provider-status/context-bridge',
                               json={'dataset_tag':tag,'provider':provider},headers={'Accept-Encoding':'identity'}) as response:
                if (response.status_code != 200 or response.headers.get('content-encoding','identity').lower() != 'identity'
                        or response.headers.get('content-type','').split(';',1)[0].lower() != 'application/json'):
                    raise HTTPException(503, 'Stav klíčenky nelze ověřit; předchozí kontrola může ještě probíhat.')
                raw = bytearray()
                for block in response.iter_raw():
                    raw.extend(block)
                    if len(raw) > 4096: raise ValueError('Oversized response')
        result = TypeAdapter(agent_provider_credential_context.Context).validate_json(bytes(raw))
        if result.provider != provider or _dataset_tag() != tag or not 0 <= time.time()-result.observed_at <= 30:
            raise ValueError('Invalid observation')
        return result
    except (httpx.HTTPError,httpx.StreamError,ValueError,OSError):
        raise HTTPException(503, 'Stav klíčenky nelze ověřit; předchozí kontrola může ještě probíhat.') from None
