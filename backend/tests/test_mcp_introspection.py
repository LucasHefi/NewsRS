import asyncio
import base64
import datetime
import json
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from newsrs.mcp_introspection import IntrospectionVerifier
from newsrs.mcp_remote_experiment import create_introspection_experimental_app

ISSUER = 'https://identity.example'
RESOURCE = 'http://127.0.0.1:18777/mcp'


@pytest.fixture
def service(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]), critical=False)
        .sign(key, hashes.SHA256()))
    certfile, keyfile = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    state = {'claims': {'active': True, 'iss': ISSUER, 'aud': RESOURCE, 'exp': int(time.time()) + 300,
                        'client_id': 'caller', 'sub': 'person', 'scope': 'NEWS'}, 'calls': []}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def do_POST(self):
            body = self.rfile.read(int(self.headers['Content-Length'])).decode()
            state['calls'].append((self.headers.get('Authorization'), parse_qs(body)))
            raw = state.get('raw', json.dumps(state['claims']).encode())
            self.send_response(state.get('status', 200))
            self.send_header('Content-Type', state.get('content_type', 'application/json'))
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(certfile, keyfile)
    server.socket = server_tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    context = ssl.create_default_context(cafile=str(certfile))
    endpoint = f'https://localhost:{server.server_port}/introspect'
    try: yield endpoint, context, state
    finally: server.shutdown(); thread.join(); server.server_close()


def verifier(service):
    endpoint, context, _ = service
    return IntrospectionVerifier(endpoint, issuer=ISSUER, audience=RESOURCE, client_id='client:id',
                                 client_secret='secret+value', tls_context=context)


def test_https_and_no_cache(service):
    _, _, state = service
    check = verifier(service)
    result = asyncio.run(check.verify_token('synthetic-token'))
    assert result and result.scopes == ['NEWS'] and result.resource == RESOURCE
    auth, form = state['calls'][0]
    assert base64.b64decode(auth.removeprefix('Basic ')).decode() == 'client%3Aid:secret%2Bvalue'
    assert form == {'token': ['synthetic-token'], 'token_type_hint': ['access_token']}
    state['claims']['active'] = False
    assert asyncio.run(check.verify_token('synthetic-token')) is None
    assert len(state['calls']) == 2


@pytest.mark.parametrize('change', [
    {'active': False}, {'active': 1}, {'iss': 'https://other.example'}, {'aud': 'https://other.example'},
    {'exp': 0}, {'exp': True}, {'iat': 9999999999}, {'nbf': 9999999999},
    {'client_id': ''}, {'scope': 'NEWS\nWRITE'}, {'token_type': 'Basic'},
])
def test_rejects_invalid_claims(service, change):
    service[2]['claims'].update(change)
    assert asyncio.run(verifier(service).verify_token('synthetic-token')) is None


@pytest.mark.parametrize('change', [
    {'raw': b'{"active":true,"active":true}'}, {'raw': b'x' * 17000},
    {'status': 302}, {'status': 503}, {'content_type': 'text/html'},
])
def test_rejects_invalid_service_responses(service, change):
    service[2].update(change)
    assert asyncio.run(verifier(service).verify_token('synthetic-token')) is None


def test_tls_verification_is_required(service):
    endpoint, _, _ = service
    untrusted = IntrospectionVerifier(endpoint, issuer=ISSUER, audience=RESOURCE, client_id='id', client_secret='secret')
    assert asyncio.run(untrusted.verify_token('synthetic-token')) is None
    context = ssl.create_default_context(); context.check_hostname = False; context.verify_mode = ssl.CERT_NONE
    with pytest.raises(ValueError):
        IntrospectionVerifier(endpoint, issuer=ISSUER, audience=RESOURCE, client_id='id', client_secret='secret', tls_context=context)
    with pytest.raises(ValueError):
        IntrospectionVerifier('http://localhost/introspect', issuer=ISSUER, audience=RESOURCE, client_id='id', client_secret='secret')


def test_mcp_revocation_and_unavailable_service_fail_closed(service, monkeypatch):
    endpoint, context, state = service
    monkeypatch.delenv('NEWSRS_MCP_ALLOWED_SCOPES', raising=False)
    app = create_introspection_experimental_app(endpoint, issuer_url=ISSUER, resource_url=RESOURCE,
        client_id='id', client_secret='secret', tls_context=context)
    headers = {'Authorization': 'Bearer synthetic-token', 'Accept': 'application/json, text/event-stream'}
    payload = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': {}}
    with TestClient(app, base_url='http://127.0.0.1:18777') as client:
        first = client.post('/mcp', headers=headers, json=payload)
        assert first.status_code == 200
        assert 'list_articles' in {item['name'] for item in first.json()['result']['tools']}
        state['claims']['active'] = False
        assert client.post('/mcp', headers=headers, json=payload).status_code == 401
        state['status'] = 503
        assert client.post('/mcp', headers=headers, json=payload).status_code == 401
        assert len(state['calls']) == 3
