"""Explicit OS-backed storage for AI credentials; no API or UI is wired yet.

We select known system backends directly, never keyring autodiscovery or a
plaintext fallback. Calls can trigger an OS unlock prompt and may block.
"""
from enum import Enum
import sys
from typing import Protocol


class CredentialFailure(str, Enum):
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"
    ACCESS = "access"


class CredentialError(Exception):
    def __init__(self, category: CredentialFailure):
        self.category = category
        super().__init__(f"Systémovou klíčenku nelze použít ({category.value}).")


class Backend(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def delete_password(self, service: str, username: str) -> None: ...


def _provider(value: str) -> str:
    if not isinstance(value, str) or value not in {"openai", "anthropic"}:
        raise CredentialError(CredentialFailure.INVALID)
    return f"org.newsrs.ai.{value}"


def _valid_key(value: object) -> bool:
    return (isinstance(value, str) and 1 <= len(value) <= 4096
            and all(33 <= ord(ch) <= 126 for ch in value))


def system_backend() -> Backend:
    """Only documented system stores; never defer to a user-configured plugin."""
    try:
        if sys.platform.startswith("linux"):
            from keyring.backends.SecretService import Keyring
            return Keyring()
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring
            result = WinVaultKeyring()
            result.persist = "local machine"
            return result
    except Exception:
        raise CredentialError(CredentialFailure.UNAVAILABLE) from None
    raise CredentialError(CredentialFailure.UNAVAILABLE)


class CredentialStore:
    def __init__(self, backend: Backend):
        self._backend = backend

    @classmethod
    def system(cls):
        return cls(system_backend())

    def put(self, provider: str, key: str) -> None:
        service = _provider(provider)
        if not _valid_key(key):
            raise CredentialError(CredentialFailure.INVALID)
        try:
            self._backend.set_password(service, "api-key", key)
        except Exception:
            raise CredentialError(CredentialFailure.ACCESS) from None

    def get(self, provider: str) -> str | None:
        service = _provider(provider)
        try:
            value = self._backend.get_password(service, "api-key")
        except Exception:
            raise CredentialError(CredentialFailure.ACCESS) from None
        if value is not None and not _valid_key(value):
            raise CredentialError(CredentialFailure.INVALID)
        return value

    def delete(self, provider: str) -> bool:
        service = _provider(provider)
        try:
            if self._backend.get_password(service, "api-key") is None:
                return False
            self._backend.delete_password(service, "api-key")
            return True
        except Exception:
            raise CredentialError(CredentialFailure.ACCESS) from None
