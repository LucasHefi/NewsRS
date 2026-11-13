"""Explicit OS keyring operations; credentials never appear in responses."""
from typing import Literal
from contextlib import contextmanager
import threading

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, SecretStr

from newsrs.credential_store import CredentialError, CredentialFailure, CredentialStore

router = APIRouter(prefix='/api/v1/provider-credentials', tags=['provider-credentials'])
Provider = Literal['openai', 'anthropic']
_provider_locks = {provider: threading.Lock() for provider in ('openai', 'anthropic')}
_provider_revisions = {provider: 0 for provider in ('openai', 'anthropic')}


def _credential_revision(provider: Provider) -> int:
    # Caller holds the matching provider lock.
    return _provider_revisions[provider]


def _credential_changed(provider: Provider) -> None:
    # Caller holds the matching provider lock. Count even a write of the same
    # value, so an intervening local change back to the old value is visible.
    _provider_revisions[provider] += 1


@contextmanager
def _credential_operation(provider: Provider):
    # OS dialogs can block indefinitely. Never queue another operation behind
    # one that may still complete after its caller has disconnected.
    lock = _provider_locks[provider]
    if not lock.acquire(blocking=False):
        raise HTTPException(409, 'Jiná operace s klíčem tohoto poskytovatele stále probíhá. Zkuste ověření později.',
                            headers={'Cache-Control': 'no-store'})
    try:
        yield
    finally:
        lock.release()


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
        with _credential_operation(provider):
            CredentialStore.system().put(provider, data.key.get_secret_value())
            _credential_changed(provider)
    except CredentialError as exc:
        raise _error(exc) from None
    return {'saved': True}


@router.post('/{provider}/check')
def check_credential(provider: Provider, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        with _credential_operation(provider):
            present = CredentialStore.system().get(provider) is not None
    except CredentialError as exc:
        raise _error(exc) from None
    return {'present': present}


@router.delete('/{provider}')
def delete_credential(provider: Provider, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        with _credential_operation(provider):
            removed = CredentialStore.system().delete(provider)
            if removed: _credential_changed(provider)
    except CredentialError as exc:
        raise _error(exc) from None
    return {'removed': removed}
