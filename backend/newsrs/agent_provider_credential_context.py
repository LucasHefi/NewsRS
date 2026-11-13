"""Opaque, process-bound precondition for future agent keyring changes.

This module does not expose keyring mutation or an agent endpoint. The keyed
identity is not a password hash and becomes invalid when this process restarts.
"""
import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from newsrs.credential_store import CredentialStore, _valid_key
from newsrs.provider_credentials import Provider, _credential_changed, _credential_operation, _credential_revision

_identity_key = secrets.token_bytes(32)


def _reset_after_fork():
    global _identity_key
    _identity_key = secrets.token_bytes(32)


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_reset_after_fork)


class Context(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    provider: Provider
    state: Literal['present','absent']
    identity: str = Field(pattern=r'^[0-9a-f]{64}$')
    observed_at: float = Field(ge=0, allow_inf_nan=False)


def _identity(provider: Provider, value: str | None) -> str:
    marker = b'absent' if value is None else b'present\0' + value.encode('utf-8')
    revision = str(_credential_revision(provider)).encode('ascii')
    return hmac.new(_identity_key, provider.encode('ascii') + b'\0' + revision + b'\0' + marker, hashlib.sha256).hexdigest()


def snapshot(provider: Provider) -> Context:
    """Read once under the same in-process lock as all normal keyring writes."""
    with _credential_operation(provider):
        value = CredentialStore.system().get(provider)
        return Context(provider=provider, state='absent' if value is None else 'present',
                       identity=_identity(provider, value), observed_at=time.time())


def apply_if_current(provider: Provider, identity: str, action: Literal['save','delete'], key: str | None = None) -> str:
    """Compare and change under the ordinary in-process provider lock.

    Callers must separately enforce authorization, confirmation, durable
    single-use dispatch and recovery. Other processes cannot be coordinated by
    this lock, and an exception may occur after a keyring side effect.
    """
    if (provider not in ('openai','anthropic') or not isinstance(identity,str)
            or not re.fullmatch(r'[0-9a-f]{64}',identity) or action not in ('save','delete')
            or (action == 'save' and not _valid_key(key)) or (action == 'delete' and key is not None)):
        raise ValueError('Neplatný požadavek.')
    with _credential_operation(provider):
        store = CredentialStore.system()
        current = store.get(provider)
        if not hmac.compare_digest(_identity(provider,current),identity): return 'stale'
        if action == 'save':
            store.put(provider,key)
            _credential_changed(provider)
            return 'saved'
        if store.delete(provider):
            _credential_changed(provider)
            return 'deleted'
        return 'absent'
