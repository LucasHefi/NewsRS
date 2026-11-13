import asyncio
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import httpx2
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken
import uvicorn

from newsrs.mcp_remote_experiment import create_experimental_app

RESOURCE = 'http://127.0.0.1:18777/mcp'
HEADERS = {'Accept': 'application/json, text/event-stream', 'Content-Type': 'application/json'}


class Verifier:
    def __init__(self): self.revoked = set()
    async def verify_token(self, token):
        if token == 'broken': raise RuntimeError('synthetic verifier secret')
        if token in self.revoked or token not in {'news', 'write', 'expired', 'wrong-resource', 'boundary'}: return None
        return AccessToken(token=token, client_id='test-client',
            scopes=['NEWS'] if token == 'news' else ['NEWS_WRITE'],
            expires_at=int(time.time()) - 1 if token == 'expired' else int(time.time()) if token == 'boundary' else int(time.time()) + 60,
            resource='http://127.0.0.1:18777/other' if token == 'wrong-resource' else RESOURCE)


def request(client, method, token=None, params=None):
    headers = {**HEADERS, **({'Authorization': 'Bearer ' + token} if token else {})}
    return client.post('/mcp', headers=headers, json={'jsonrpc':'2.0', 'id':1, 'method':method, 'params':params or {}})


def test_http_auth_and_request_scopes_are_separate(monkeypatch):
    monkeypatch.delenv('NEWSRS_MCP_ALLOWED_SCOPES', raising=False)
    verifier = Verifier()
    app = create_experimental_app(verifier, issuer_url='http://127.0.0.1:18778', resource_url=RESOURCE)
    with TestClient(app, base_url='http://127.0.0.1:18777') as client:
        unauthenticated = request(client, 'tools/list')
        assert unauthenticated.status_code == 401 and 'resource_metadata=' in unauthenticated.headers['www-authenticate']
        metadata = client.get('/.well-known/oauth-protected-resource/mcp')
        assert metadata.status_code == 200 and metadata.json()['resource'] == RESOURCE
        assert metadata.json()['authorization_servers'] == ['http://127.0.0.1:18778']
        for token in (None, 'unknown', 'expired', 'wrong-resource', 'boundary', 'broken'):
            assert request(client, 'tools/list', token).status_code == 401
        duplicate = client.post('/mcp', headers=[*HEADERS.items(), ('Authorization','Bearer news'),('Authorization','Bearer write')],
                                json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
        assert duplicate.status_code == 400 and duplicate.headers['cache-control'] == 'no-store'
        assert request(client, 'tools/list', 'news').headers['content-type'].startswith('application/json')
        assert client.post('/mcp', headers={**HEADERS,'Authorization':'Bearer news','Origin':'https://evil.example'},
                           json={'jsonrpc':'2.0','id':1,'method':'tools/list'}).status_code == 403
        assert client.post('/mcp', headers={**HEADERS,'Authorization':'Bearer news','Host':'evil.example'},
                           json={'jsonrpc':'2.0','id':1,'method':'tools/list'}).status_code == 421
        news = request(client, 'tools/list', 'news')
        assert news.status_code == 200
        assert news.headers['cache-control'] == 'no-store' and news.headers['x-content-type-options'] == 'nosniff'
        names = {tool['name'] for tool in news.json()['result']['tools']}
        assert 'list_articles' in names and not ({'decide_article','request_article_review','request_article_reviews','playlist_remove'} & names)
        write = request(client, 'tools/list', 'write')
        names = {tool['name'] for tool in write.json()['result']['tools']}
        assert names == {'decide_article','request_article_review','request_article_reviews'}
        hidden = request(client, 'tools/call', 'news', {'name':'decide_article', 'arguments':{}})
        assert hidden.status_code == 200 and hidden.json()['result']['isError'] is True
        assert 'povoluje' in str(hidden.json())
        verifier.revoked.add('news')
        assert request(client, 'tools/list', 'news').status_code == 401
        assert request(client, 'tools/list', 'write').status_code == 200


def test_local_restriction_also_limits_http_token(monkeypatch):
    monkeypatch.setenv('NEWSRS_MCP_ALLOWED_SCOPES', 'PROMPTS')
    app = create_experimental_app(Verifier(), issuer_url='http://127.0.0.1:18778', resource_url=RESOURCE)
    with TestClient(app, base_url='http://127.0.0.1:18777') as client:
        assert request(client, 'tools/list', 'news').json()['result']['tools'] == []
        blocked = request(client, 'tools/call', 'news', {'name':'list_articles', 'arguments':{}})
        assert blocked.status_code == 200 and blocked.json()['result']['isError'] is True


def test_concurrent_clients_do_not_share_scope_context(monkeypatch):
    monkeypatch.delenv('NEWSRS_MCP_ALLOWED_SCOPES', raising=False)
    app = create_experimental_app(Verifier(), issuer_url='http://127.0.0.1:18778', resource_url=RESOURCE)
    with TestClient(app, base_url='http://127.0.0.1:18777') as client:
        def fetch(token):
            response = request(client, 'tools/list', token)
            assert response.status_code == 200
            return token, {item['name'] for item in response.json()['result']['tools']}
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(fetch, ['news', 'write'] * 12))
        for token, names in results:
            assert ('list_articles' in names) == (token == 'news')
            assert ('decide_article' in names) == (token == 'write')


def test_real_mcp_client_over_disposable_loopback(monkeypatch):
    monkeypatch.delenv('NEWSRS_MCP_ALLOWED_SCOPES', raising=False)
    monkeypatch.setattr('newsrs.mcp_audio_server._page', lambda *_args, **_kwargs: {'items':[], 'next_offset':None})
    listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
    port = listener.getsockname()[1]
    resource = f'http://127.0.0.1:{port}/mcp'
    class LocalVerifier:
        async def verify_token(self, token):
            if token != 'synthetic-token': return None
            return AccessToken(token=token, client_id='disposable', scopes=['NEWS'],
                               expires_at=int(time.time())+60, resource=resource)
    app = create_experimental_app(LocalVerifier(), issuer_url='http://127.0.0.1:18778', resource_url=resource)
    server = uvicorn.Server(uvicorn.Config(app, log_level='warning', access_log=False, proxy_headers=False))
    thread = threading.Thread(target=server.run, kwargs={'sockets':[listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic()+10
        while not server.started and thread.is_alive() and time.monotonic()<deadline: time.sleep(.05)
        assert server.started
        async def exercise():
            async with httpx2.AsyncClient(headers={'Authorization':'Bearer synthetic-token'}, trust_env=False) as http:
                async with streamable_http_client(resource, http_client=http) as (read, write):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        names = {tool.name for tool in (await client.list_tools()).tools}
                        assert 'list_articles' in names and 'decide_article' not in names
                        allowed = await client.call_tool('list_articles', {})
                        assert not allowed.is_error and allowed.structured_content == {'items':[], 'next_offset':None}
                        result = await client.call_tool('decide_article', {})
                        assert result.is_error and 'povoluje' in str(result.content)
        asyncio.run(exercise())
    finally:
        server.should_exit = True; thread.join(timeout=10); listener.close()
    assert not thread.is_alive()


@pytest.mark.parametrize('url', ['http://example.org/mcp', 'https://example.org/other',
                                  'https://user@example.org/mcp', 'https://example.org/mcp?x=1'])
def test_unsafe_resource_configuration_is_rejected(url):
    with pytest.raises(ValueError):
        create_experimental_app(Verifier(), issuer_url='https://identity.example.org', resource_url=url)
