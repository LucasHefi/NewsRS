import asyncio
import base64
import json
import socket
import threading
import time

import jwt
import pytest
import httpx2
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
import uvicorn

from newsrs.mcp_jwt_verifier import PinnedJWTVerifier
from newsrs.mcp_remote_experiment import create_pinned_jwt_experimental_app

ISSUER = 'https://identity.example.test/'
RESOURCE = 'http://127.0.0.1:18777/mcp'


@pytest.fixture(scope='module')
def keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return private, public


def claims():
    now = int(time.time())
    return {'iss':ISSUER, 'aud':RESOURCE, 'sub':'synthetic-user', 'client_id':'synthetic-client',
            'iat':now, 'exp':now + 300, 'jti':'synthetic-id', 'scope':'NEWS PROMPTS'}


def encode(key, payload, headers=None):
    return jwt.encode(payload, key, algorithm='RS256', headers={'typ':'at+jwt', **(headers or {})})


def test_signed_access_token_yields_exact_scopes(keys):
    private, public = keys
    verifier = PinnedJWTVerifier(public, issuer=ISSUER, audience=RESOURCE)
    token = encode(private, claims())
    result = asyncio.run(verifier.verify_token(token))
    assert result is not None and result.scopes == ['NEWS', 'PROMPTS']
    assert result.resource == RESOURCE and result.subject == 'synthetic-user'
    modified = claims(); modified['aud'] = [RESOURCE, 'https://other.example.test/']
    assert asyncio.run(verifier.verify_token(encode(private, modified))) is not None


@pytest.mark.parametrize('change', [
    {'iss':'https://other.example.test/'}, {'aud':'https://other.example.test/'},
    {'exp':1}, {'iat':1}, {'iat':True}, {'iat':4102444800},
    {'nbf':4102444800},
    {'scope':'NEWS  PROMPTS'}, {'scope':['NEWS']}, {'sub':''}, {'client_id':''}, {'jti':''},
])
def test_bad_claims_fail_closed(keys, change):
    private, public = keys
    verifier = PinnedJWTVerifier(public, issuer=ISSUER, audience=RESOURCE)
    assert asyncio.run(verifier.verify_token(encode(private, {**claims(), **change}))) is None


@pytest.mark.parametrize('headers', [{'typ':'JWT'}, {'typ':'id+jwt'}, {'jku':'https://evil.example/key'},
                                     {'jwk':{'kty':'RSA'}}, {'crit':['unrecognized']}])
def test_wrong_type_and_untrusted_key_headers_fail_closed(keys, headers):
    private, public = keys
    verifier = PinnedJWTVerifier(public, issuer=ISSUER, audience=RESOURCE)
    assert asyncio.run(verifier.verify_token(encode(private, claims(), headers))) is None


def test_invalid_signature_unsigned_and_private_keys_are_rejected(keys):
    private, public = keys
    verifier = PinnedJWTVerifier(public, issuer=ISSUER, audience=RESOURCE)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert asyncio.run(verifier.verify_token(encode(other, claims()))) is None
    assert asyncio.run(verifier.verify_token(jwt.encode(claims(), key='', algorithm='none', headers={'typ':'at+jwt'}))) is None
    secret = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    with pytest.raises(ValueError): PinnedJWTVerifier(secret, issuer=ISSUER, audience=RESOURCE)
    weak = rsa.generate_private_key(public_exponent=65537, key_size=1024).public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    with pytest.raises(ValueError): PinnedJWTVerifier(weak, issuer=ISSUER, audience=RESOURCE)
    with pytest.raises(ValueError): PinnedJWTVerifier(public, issuer=ISSUER, audience=RESOURCE, max_lifetime_seconds=3601)


def test_signed_duplicate_claims_are_rejected(keys):
    private, public = keys
    verifier = PinnedJWTVerifier(public, issuer=ISSUER, audience=RESOURCE)
    def part(data): return base64.urlsafe_b64encode(data).rstrip(b'=')
    header = part(b'{"alg":"RS256","typ":"at+jwt"}')
    payload = part(json.dumps(claims(), separators=(',', ':')).encode()[:-1] + b',"scope":"NEWS_WRITE"}')
    signed = header + b'.' + payload
    signature = private.sign(signed, padding.PKCS1v15(), hashes.SHA256())
    assert asyncio.run(verifier.verify_token((signed + b'.' + part(signature)).decode())) is None


def test_missing_required_claim_and_unscoped_token(keys):
    private, public = keys
    verifier = PinnedJWTVerifier(public, issuer=ISSUER, audience=RESOURCE)
    without_jti = claims(); del without_jti['jti']
    assert asyncio.run(verifier.verify_token(encode(private, without_jti))) is None
    no_scopes = claims(); del no_scopes['scope']
    assert asyncio.run(verifier.verify_token(encode(private, no_scopes))).scopes == []


def test_signed_token_drives_http_scope_and_expired_token_fails(keys, monkeypatch):
    private, public = keys
    monkeypatch.delenv('NEWSRS_MCP_ALLOWED_SCOPES', raising=False)
    app = create_pinned_jwt_experimental_app(public, issuer_url=ISSUER, resource_url=RESOURCE)
    with TestClient(app, base_url='http://127.0.0.1:18777') as client:
        def call(token):
            return client.post('/mcp', headers={'Authorization':'Bearer '+token,'Accept':'application/json, text/event-stream'},
                json={'jsonrpc':'2.0','id':1,'method':'tools/list'})
        response = call(encode(private, claims()))
        assert response.status_code == 200
        names = {item['name'] for item in response.json()['result']['tools']}
        assert 'list_articles' in names and 'get_prompt' in names and 'decide_article' not in names
        assert call(encode(private, {**claims(), 'exp':1})).status_code == 401


def test_real_mcp_http_client_with_signed_token(keys, monkeypatch):
    private, public = keys
    monkeypatch.delenv('NEWSRS_MCP_ALLOWED_SCOPES', raising=False)
    monkeypatch.setattr('newsrs.mcp_audio_server._page', lambda *_args, **_kwargs: {'items':[], 'next_offset':None})
    listener = socket.socket(); listener.bind(('127.0.0.1', 0)); listener.listen(128)
    resource = f'http://127.0.0.1:{listener.getsockname()[1]}/mcp'
    token = encode(private, {**claims(), 'aud':resource})
    app = create_pinned_jwt_experimental_app(public, issuer_url=ISSUER, resource_url=resource)
    server = uvicorn.Server(uvicorn.Config(app, log_level='warning', access_log=False, proxy_headers=False))
    thread = threading.Thread(target=server.run, kwargs={'sockets':[listener]}, daemon=True); thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline: time.sleep(.05)
        assert server.started
        async def exercise():
            async with httpx2.AsyncClient(headers={'Authorization':'Bearer '+token}, trust_env=False) as http:
                async with streamable_http_client(resource, http_client=http) as (read, write):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        names = {tool.name for tool in (await client.list_tools()).tools}
                        assert 'list_articles' in names and 'decide_article' not in names
                        assert not (await client.call_tool('list_articles', {})).is_error
                        assert (await client.call_tool('decide_article', {})).is_error
        asyncio.run(exercise())
    finally:
        server.should_exit = True; thread.join(timeout=10); listener.close()
    assert not thread.is_alive()
