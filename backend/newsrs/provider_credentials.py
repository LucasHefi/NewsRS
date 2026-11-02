"""Explicit OS keyring operations; credentials never appear in responses."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, SecretStr

from newsrs.credential_store import CredentialError, CredentialFailure, CredentialStore

router = APIRouter(prefix='/api/v1/provider-credentials', tags=['provider-credentials'])
Provider = Literal['openai', 'anthropic']


class CredentialInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    key: SecretStr


def _error(exc: CredentialError):
    if exc.category == CredentialFailure.INVALID:
        return HTTPException(status_code=422, detail='Přístupový klíč nemá platný formát.')
    return HTTPException(status_code=503, detail='Systémová klíčenka není dostupná nebo ji nelze otevřít.')


@router.put('/{provider}')
def save_credential(provider: Provider, data: CredentialInput, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        CredentialStore.system().put(provider, data.key.get_secret_value())
    except CredentialError as exc:
        raise _error(exc) from None
    return {'saved': True}


@router.post('/{provider}/check')
def check_credential(provider: Provider, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        present = CredentialStore.system().get(provider) is not None
    except CredentialError as exc:
        raise _error(exc) from None
    return {'present': present}


@router.delete('/{provider}')
def delete_credential(provider: Provider, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        removed = CredentialStore.system().delete(provider)
    except CredentialError as exc:
        raise _error(exc) from None
    return {'removed': removed}
