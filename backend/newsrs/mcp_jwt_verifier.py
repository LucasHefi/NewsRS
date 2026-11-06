"""Pinned-key, offline verifier for RFC 9068-style MCP access tokens.

This is not an identity provider, key discovery mechanism, or revocation
service. A caller must securely provision the issuer's public key and decide
how to rotate it. No listener is started by this module.
"""
import asyncio
import base64
import json
import re
import time

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from mcp.server.auth.provider import AccessToken

_PART = re.compile(r'[A-Za-z0-9_-]+\Z', re.ASCII)
_SCOPE = re.compile(r'[\x21\x23-\x5b\x5d-\x7e]+(?: [\x21\x23-\x5b\x5d-\x7e]+)*\Z', re.ASCII)


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('duplicate JSON member')
        value[key] = item
    return value


def _decode_part(part):
    if not part or not _PART.fullmatch(part): raise ValueError('invalid encoding')
    raw = base64.b64decode(part + '=' * (-len(part) % 4), altchars=b'-_', validate=True)
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(value, dict): raise ValueError('invalid JSON object')
    return value


def _identifier(value):
    return isinstance(value, str) and 1 <= len(value) <= 256 and all(33 <= ord(char) <= 126 for char in value)


class PinnedJWTVerifier:
    def __init__(self, public_key_pem: bytes, *, issuer: str, audience: str, max_lifetime_seconds: int = 900):
        if not isinstance(public_key_pem, bytes) or not 1 <= len(public_key_pem) <= 16384:
            raise ValueError('Neplatný veřejný klíč.')
        try:
            key = serialization.load_pem_public_key(public_key_pem)
        except (TypeError, ValueError):
            raise ValueError('Neplatný veřejný klíč.') from None
        if (not isinstance(key, RSAPublicKey) or key.key_size < 2048 or not _identifier(issuer) or not _identifier(audience)
                or type(max_lifetime_seconds) is not int or not 1 <= max_lifetime_seconds <= 3600):
            raise ValueError('Neplatné nastavení ověřování tokenu.')
        self._key, self._issuer, self._audience, self._maximum = key, issuer, audience, max_lifetime_seconds

    async def verify_token(self, token: str) -> AccessToken | None:
        if not isinstance(token, str) or not 1 <= len(token) <= 8192:
            return None
        return await asyncio.to_thread(self._verify, token)

    def _verify(self, token: str) -> AccessToken | None:
        try:
            parts = token.split('.')
            if len(parts) != 3 or not _PART.fullmatch(parts[2]): return None
            header, _ = _decode_part(parts[0]), _decode_part(parts[1])
            if header.get('alg') != 'RS256' or not isinstance(header.get('typ'), str) or header['typ'].lower() not in ('at+jwt', 'application/at+jwt'):
                return None
            # Do not follow token-provided key URLs or interpret unsupported
            # critical extensions; trust only the explicitly pinned key.
            if any(name in header for name in ('jku', 'jwk', 'x5u', 'x5c', 'crit', 'b64')): return None
            claims = jwt.decode(token, self._key, algorithms=['RS256'], issuer=self._issuer, audience=self._audience,
                options={'require':['iss','aud','sub','client_id','iat','exp','jti'], 'verify_signature':True})
            now = int(time.time())
            issued, expires = claims['iat'], claims['exp']
            if (type(issued) is not int or type(expires) is not int or issued > now or expires <= now
                    or not 0 < expires - issued <= self._maximum
                    or not all(_identifier(claims[name]) for name in ('sub','client_id','jti'))):
                return None
            raw_scope = claims.get('scope', '')
            if not isinstance(raw_scope, str) or len(raw_scope) > 4096 or (raw_scope and not _SCOPE.fullmatch(raw_scope)):
                return None
            scopes = raw_scope.split(' ') if raw_scope else []
            if len(scopes) > 128 or any(len(scope) > 128 for scope in scopes): return None
            return AccessToken(token=token, client_id=claims['client_id'], subject=claims['sub'],
                               scopes=scopes, expires_at=expires, resource=self._audience)
        except (jwt.PyJWTError, ValueError, TypeError, UnicodeError, KeyError, RecursionError, OverflowError):
            return None
