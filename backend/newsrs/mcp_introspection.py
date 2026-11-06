"""Experimental OAuth introspection verifier with no response cache.

The endpoint and its client credentials must be provisioned independently;
this module does not discover an issuer or start a network service.
"""
import base64
import asyncio
import json
import ssl
import time
from urllib.parse import quote_plus, urlsplit

import httpx
from mcp.server.auth.provider import AccessToken

from newsrs.mcp_jwt_verifier import _identifier, _SCOPE, _unique_object

_MAX_RESPONSE = 16384


class IntrospectionVerifier:
    def __init__(self, endpoint: str, *, issuer: str, audience: str, client_id: str, client_secret: str,
                 tls_context: ssl.SSLContext | None = None):
        try:
            parsed = urlsplit(endpoint)
            parsed.port  # Validate a port if present.
            valid_endpoint = parsed.scheme == 'https' and bool(parsed.hostname)
        except (ValueError, TypeError):
            raise ValueError('Neplatná adresa autorizační služby.') from None
        if (not valid_endpoint or parsed.username is not None or parsed.password is not None or parsed.fragment or parsed.query
                or not _identifier(issuer) or not _identifier(audience) or not _identifier(client_id)
                or not _identifier(client_secret)):
            raise ValueError('Neplatné nastavení ověřování tokenu.')
        if tls_context is None:
            tls_context = ssl.create_default_context()
        if not isinstance(tls_context, ssl.SSLContext) or tls_context.verify_mode != ssl.CERT_REQUIRED or not tls_context.check_hostname:
            raise ValueError('Ověřování TLS musí být zapnuté.')
        encoded = f'{quote_plus(client_id)}:{quote_plus(client_secret)}'.encode('ascii')
        self._authorization = 'Basic ' + base64.b64encode(encoded).decode('ascii')
        self._endpoint, self._issuer, self._audience, self._tls = endpoint, issuer, audience, tls_context

    async def verify_token(self, token: str) -> AccessToken | None:
        if not isinstance(token, str) or not 1 <= len(token) <= 8192 or any(not 33 <= ord(ch) <= 126 for ch in token):
            return None
        try:
            async with asyncio.timeout(4), httpx.AsyncClient(verify=self._tls, trust_env=False, follow_redirects=False,
                                         timeout=httpx.Timeout(3.0)) as client:
                async with client.stream('POST', self._endpoint,
                    headers={'Authorization':self._authorization, 'Accept':'application/json', 'Accept-Encoding':'identity'},
                    data={'token':token, 'token_type_hint':'access_token'}) as response:
                    if (response.status_code != 200 or response.headers.get('content-encoding', 'identity').lower() != 'identity'
                            or response.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json'):
                        return None
                    raw = bytearray()
                    async for part in response.aiter_raw():
                        if len(raw) + len(part) > _MAX_RESPONSE: return None
                        raw.extend(part)
            data = json.loads(raw, object_pairs_hook=_unique_object)
            if not isinstance(data, dict) or data.get('active') is not True or data.get('iss') != self._issuer:
                return None
            audience = data.get('aud')
            if isinstance(audience, str): audience = [audience]
            if (not isinstance(audience, list) or len(audience) > 32 or not all(_identifier(value) for value in audience)
                    or self._audience not in audience): return None
            now = int(time.time()); expires = data.get('exp'); issued = data.get('iat'); not_before = data.get('nbf')
            if (type(expires) is not int or expires <= now
                    or (issued is not None and (type(issued) is not int or issued > now))
                    or (not_before is not None and (type(not_before) is not int or not_before > now))
                    or (issued is not None and issued >= expires)
                    or (data.get('token_type') is not None and data['token_type'] != 'Bearer')
                    or not _identifier(data.get('client_id'))
                    or (data.get('sub') is not None and not _identifier(data['sub']))): return None
            raw_scope = data.get('scope', '')
            if not isinstance(raw_scope, str) or len(raw_scope) > 4096 or (raw_scope and not _SCOPE.fullmatch(raw_scope)):
                return None
            scopes = raw_scope.split(' ') if raw_scope else []
            if len(scopes) > 128 or any(len(scope) > 128 for scope in scopes): return None
            return AccessToken(token=token, client_id=data['client_id'], subject=data.get('sub'), scopes=scopes,
                               expires_at=expires, resource=self._audience)
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, UnicodeError, RecursionError, OverflowError):
            return None
