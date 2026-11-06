from fastapi.testclient import TestClient
from concurrent.futures import ThreadPoolExecutor
import threading

from newsrs.credential_store import CredentialStore
from newsrs.main import app


def test_keyring_api_uses_explicit_actions_and_never_returns_secret(monkeypatch):
    values = {}
    class FakeKeyring:
        def get_password(self, service, username): return values.get((service, username))
        def set_password(self, service, username, value): values[(service, username)] = value
        def delete_password(self, service, username): del values[(service, username)]
    monkeypatch.setattr('newsrs.provider_credentials.CredentialStore.system', lambda: CredentialStore(FakeKeyring()))
    client = TestClient(app)
    secret = 'test-key-never-return-93'
    rejected = client.put('/api/v1/provider-credentials/openai', json={'key': secret}, headers={'Origin': 'https://untrusted.example'})
    assert rejected.status_code == 403 and not values and secret not in rejected.text
    response = client.put('/api/v1/provider-credentials/openai', json={'key': secret})
    assert response.status_code == 200 and response.json() == {'saved': True}
    assert response.headers['cache-control'] == 'no-store' and secret not in response.text
    response = client.post('/api/v1/provider-credentials/openai/check')
    assert response.json() == {'present': True} and secret not in response.text
    assert client.post('/api/v1/provider-credentials/anthropic/check').json() == {'present': False}
    assert client.put('/api/v1/provider-credentials/openai', json={'key': secret + ' forbidden space'}).status_code == 422
    assert client.put('/api/v1/provider-credentials/elsewhere', json={'key': secret}).status_code == 422
    assert client.delete('/api/v1/provider-credentials/openai').json() == {'removed': True}
    assert client.post('/api/v1/provider-credentials/openai/check').json() == {'present': False}


def test_keyring_errors_are_sanitized(monkeypatch):
    class FailingBackend:
        def get_password(self, *_): raise RuntimeError('sensitive-backend-message')
        def set_password(self, *_): raise RuntimeError('sensitive-backend-message')
    monkeypatch.setattr('newsrs.provider_credentials.CredentialStore.system', lambda: CredentialStore(FailingBackend()))
    client = TestClient(app)
    for response in (client.post('/api/v1/provider-credentials/openai/check'), client.put('/api/v1/provider-credentials/openai', json={'key': 'test-key'})):
        assert response.status_code == 503
        assert 'sensitive-backend-message' not in response.text and 'test-key' not in response.text


def test_same_provider_operations_are_not_queued_while_keyring_is_blocked(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    values = {}
    class SlowKeyring:
        def get_password(self, service, username): return values.get((service, username))
        def set_password(self, service, username, value):
            if service.endswith('.openai'):
                entered.set()
                if not release.wait(5): raise RuntimeError('test timeout')
            values[(service, username)] = value
        def delete_password(self, service, username): del values[(service, username)]
    monkeypatch.setattr('newsrs.provider_credentials.CredentialStore.system', lambda: CredentialStore(SlowKeyring()))
    client = TestClient(app)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.put, '/api/v1/provider-credentials/openai', json={'key': 'synthetic-key'})
        try:
            assert entered.wait(5)
            for result in (client.post('/api/v1/provider-credentials/openai/check'),
                           client.delete('/api/v1/provider-credentials/openai'),
                           client.put('/api/v1/provider-credentials/openai', json={'key': 'second-key'})):
                assert result.status_code == 409 and result.headers['cache-control'] == 'no-store'
                assert 'synthetic-key' not in result.text and 'second-key' not in result.text
            assert client.put('/api/v1/provider-credentials/anthropic', json={'key': 'other-key'}).status_code == 200
        finally:
            release.set()
        assert pending.result(timeout=5).json() == {'saved': True}
    assert client.post('/api/v1/provider-credentials/openai/check').json() == {'present': True}
    assert values[('org.newsrs.ai.openai', 'api-key')] == 'synthetic-key'
