import pytest

from newsrs.credential_store import CredentialError, CredentialFailure, CredentialStore, system_backend


class MemoryBackend:
    def __init__(self):
        self.values = {}
        self.broken = False

    def _check(self):
        if self.broken:
            raise RuntimeError("secret-ABC and private keyring details")

    def get_password(self, service, username):
        self._check()
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self._check()
        self.values[(service, username)] = password

    def delete_password(self, service, username):
        self._check()
        del self.values[(service, username)]


def test_isolated_credentials_lifecycle_without_provider_or_storage_leaks():
    backend = MemoryBackend()
    store = CredentialStore(backend)
    store.put("openai", "secret-ABC")
    store.put("anthropic", "secret-XYZ")
    assert store.get("openai") == "secret-ABC"
    assert store.get("anthropic") == "secret-XYZ"
    assert "secret" not in repr(store)
    assert store.delete("openai") is True
    assert store.delete("openai") is False
    assert store.get("anthropic") == "secret-XYZ"


@pytest.mark.parametrize("provider,key", [("other", "secret"), ("openai", ""), ("openai", "newline\nkey"),
                                           ("openai", "key with spaces"), ("openai", "x" * 4097)])
def test_invalid_keys_never_reach_storage(provider, key):
    backend = MemoryBackend()
    with pytest.raises(CredentialError) as error:
        CredentialStore(backend).put(provider, key)
    assert error.value.category is CredentialFailure.INVALID
    assert backend.values == {}


def test_store_exceptions_do_not_expose_sensitive_detail():
    backend = MemoryBackend(); backend.broken = True
    store = CredentialStore(backend)
    for action in (lambda: store.put("openai", "secret-ABC"), lambda: store.get("openai"), lambda: store.delete("openai")):
        with pytest.raises(CredentialError) as error:
            action()
        assert error.value.category is CredentialFailure.ACCESS
        assert "secret" not in str(error.value) and "private" not in str(error.value)


def test_no_system_backend_for_unsupported_platform(monkeypatch):
    monkeypatch.setattr("newsrs.credential_store.sys.platform", "unsupported")
    with pytest.raises(CredentialError) as error:
        system_backend()
    assert error.value.category is CredentialFailure.UNAVAILABLE


def test_linux_selection_does_not_use_keyring_autodiscovery(monkeypatch):
    monkeypatch.setattr("newsrs.credential_store.sys.platform", "linux")
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")
    backend = system_backend()
    assert type(backend).__module__ == "keyring.backends.SecretService"
