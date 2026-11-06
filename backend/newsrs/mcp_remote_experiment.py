"""Experimental MCP HTTP resource-server foundation; no runnable listener.

The caller must supply a real OAuth verifier. This module does not issue
tokens, configure a reverse proxy, or expose a service by itself.
"""
import asyncio
import time
from urllib.parse import urlsplit

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AnyHttpUrl
from starlette.responses import JSONResponse

from newsrs.mcp_audio_server import SafeMCPServer, mcp
from newsrs.mcp_scope_policy import tool_allowed


def _safe_url(value: str, *, resource: bool) -> str:
    parsed = urlsplit(value)
    if (parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment
            or not parsed.hostname or parsed.scheme not in ('http', 'https')
            or (parsed.scheme == 'http' and parsed.hostname not in ('127.0.0.1', 'localhost', '::1'))
            or (resource and parsed.path != '/mcp')):
        raise ValueError('Neplatná adresa autorizační služby nebo MCP.')
    return value


class _StrictVerifier:
    def __init__(self, delegate, resource):
        self.delegate = delegate
        self.resource = str(AnyHttpUrl(resource)).removesuffix('/')

    async def verify_token(self, token: str) -> AccessToken | None:
        if not isinstance(token, str) or not 1 <= len(token) <= 8192 or any(not 33 <= ord(ch) <= 126 for ch in token):
            return None
        try:
            result = await asyncio.wait_for(self.delegate.verify_token(token), timeout=5)
            if (not isinstance(result, AccessToken) or result.token != token
                    or type(result.expires_at) is not int or result.expires_at <= int(time.time())
                    or not result.client_id or len(result.client_id) > 256 or not isinstance(result.scopes, list)
                    or len(result.scopes) > 128 or any(not isinstance(scope, str) or not 1 <= len(scope) <= 128 for scope in result.scopes)
                    or str(AnyHttpUrl(result.resource or '')).removesuffix('/') != self.resource):
                return None
            return result
        except Exception:
            # The verifier can fail closed without exposing tokens or upstream errors.
            return None


class _SingleAuthorization:
    def __init__(self, app): self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http' and sum(1 for key, _ in scope.get('headers', []) if key.lower() == b'authorization') > 1:
            return await JSONResponse({'detail':'Neplatná autorizace.'}, status_code=400,
                                      headers={'Cache-Control':'no-store'})(scope, receive, send)
        async def safe_send(message):
            if message['type'] == 'http.response.start':
                headers = [(key, value) for key, value in message.get('headers', [])
                           if key.lower() not in (b'cache-control', b'x-content-type-options')]
                message = {**message, 'headers': headers + [(b'cache-control', b'no-store'), (b'x-content-type-options', b'nosniff')]}
            await send(message)
        return await self.app(scope, receive, safe_send)


class _AuthenticatedServer(SafeMCPServer):
    @staticmethod
    def _request_scopes() -> frozenset[str]:
        token = get_access_token()
        if token is None:
            raise ToolError('Oprávnění požadavku není dostupné.')
        return frozenset(token.scopes)

    async def list_tools(self):
        scopes = self._request_scopes()
        return [tool for tool in await super().list_tools() if tool_allowed(tool.name, scopes)]

    async def call_tool(self, name, arguments, context=None):
        if not tool_allowed(name, self._request_scopes()):
            raise ToolError('Oprávnění požadavku tento nástroj nepovoluje.')
        return await super().call_tool(name, arguments, context)


def create_experimental_app(verifier, *, issuer_url: str, resource_url: str):
    """Create an ASGI app for explicit integration tests, not an enabled service."""
    _safe_url(issuer_url, resource=False)
    _safe_url(resource_url, resource=True)
    if verifier is None or not callable(getattr(verifier, 'verify_token', None)):
        raise ValueError('Chybí ověřovač přístupových tokenů.')
    server = _AuthenticatedServer('NewsRS experimental HTTP agent', version='0.3.0',
        tools=mcp._tool_manager.list_tools(), token_verifier=_StrictVerifier(verifier, resource_url),
        auth=AuthSettings(issuer_url=issuer_url, resource_server_url=resource_url, validate_token_resource=True))
    app = server.streamable_http_app(streamable_http_path='/mcp', json_response=True, stateless_http=True,
                                     max_request_body_size=1024 * 1024, host='127.0.0.1')
    app.add_middleware(_SingleAuthorization)
    return app


def create_pinned_jwt_experimental_app(public_key_pem: bytes, *, issuer_url: str, resource_url: str,
                                       max_lifetime_seconds: int = 900):
    """Bind the same configured issuer and resource to JWT checks and metadata."""
    from newsrs.mcp_jwt_verifier import PinnedJWTVerifier
    verifier = PinnedJWTVerifier(public_key_pem, issuer=issuer_url, audience=resource_url,
                                 max_lifetime_seconds=max_lifetime_seconds)
    return create_experimental_app(verifier, issuer_url=issuer_url, resource_url=resource_url)


def create_introspection_experimental_app(endpoint: str, *, issuer_url: str, resource_url: str,
                                          client_id: str, client_secret: str, tls_context=None):
    """Bind introspection and MCP metadata to the same issuer and resource."""
    from newsrs.mcp_introspection import IntrospectionVerifier
    verifier = IntrospectionVerifier(endpoint, issuer=issuer_url, audience=resource_url,
                                     client_id=client_id, client_secret=client_secret, tls_context=tls_context)
    return create_experimental_app(verifier, issuer_url=issuer_url, resource_url=resource_url)
