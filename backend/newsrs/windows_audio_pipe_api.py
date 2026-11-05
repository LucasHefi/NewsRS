"""Bounded ASGI adapter for an authenticated local Windows audio pipe.

The caller must authenticate and retain both process handles before invoking
this adapter. Framing and peer authentication are separate responsibilities;
this module is not a listener, a sandbox, or a public HTTP proxy.
"""
import asyncio
import base64
import json
from uuid import UUID

CHUNK_BYTES = 8192
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_AUDIO_BYTES = 128 * 1024 * 1024
MAX_REQUEST_BODY = 4096
_ALLOWED_HEADERS = {'authorization', 'origin', 'range'}
_RESPONSE_HEADERS = {b'content-type', b'content-length', b'etag', b'content-range', b'x-newsrs-playback-error'}


class PipeRequestError(ValueError):
    """Invalid or unsupported pipe request or response."""


def _request(value):
    if not isinstance(value, dict) or set(value) - {'operation', 'entry_id', 'headers', 'body'}:
        raise PipeRequestError('Invalid request fields')
    operation = value.get('operation')
    if not isinstance(operation, str):
        raise PipeRequestError('Invalid operation')
    fixed = {'playlist': ('GET', '/api/v1/playlist'), 'rules': ('GET', '/api/v1/playlist/rules'),
             'lease_acquire': ('POST', '/api/v1/playback/lease/acquire'),
             'lease_heartbeat': ('POST', '/api/v1/playback/lease/heartbeat'),
             'lease_release': ('POST', '/api/v1/playback/lease/release')}
    if operation in ('audio', 'audio_head'):
        identifier = value.get('entry_id')
        try:
            if not isinstance(identifier, str) or str(UUID(identifier)) != identifier:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            raise PipeRequestError('Invalid playlist entry') from None
        method = 'HEAD' if operation == 'audio_head' else 'GET'
        path = f'/api/v1/playlist/entries/{identifier}/audio'
    elif operation in fixed:
        if 'entry_id' in value:
            raise PipeRequestError('Unexpected playlist entry')
        method, path = fixed[operation]
    else:
        raise PipeRequestError('Unsupported operation')
    supplied = value.get('headers', {})
    if not isinstance(supplied, dict) or len(supplied) > len(_ALLOWED_HEADERS):
        raise PipeRequestError('Invalid headers')
    headers = [(b'host', b'127.0.0.1')]
    for name, item in supplied.items():
        if not isinstance(name, str) or name not in _ALLOWED_HEADERS or not isinstance(item, str) or len(item) > 1024 or '\r' in item or '\n' in item:
            raise PipeRequestError('Invalid header')
        try:
            headers.append((name.encode('ascii'), item.encode('ascii')))
        except UnicodeEncodeError:
            raise PipeRequestError('Invalid header') from None
    body = value.get('body')
    if method == 'GET' or method == 'HEAD':
        if body is not None:
            raise PipeRequestError('Unexpected body')
        payload = b''
    else:
        if body is not None and not isinstance(body, dict):
            raise PipeRequestError('Invalid body')
        try:
            payload = b'' if body is None else json.dumps(body, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
        except (TypeError, ValueError, RecursionError):
            raise PipeRequestError('Invalid body') from None
        if len(payload) > MAX_REQUEST_BODY:
            raise PipeRequestError('Request body too large')
        headers.append((b'content-type', b'application/json'))
    return operation, method, path, headers, payload


async def relay(app, value, emit):
    """Send one constrained request to ASGI and emit bounded response frames."""
    operation, method, path, headers, payload = _request(value)
    scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'}, 'http_version': '1.1',
             'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode('ascii'),
             'query_string': b'', 'root_path': '', 'headers': headers,
             'client': ('127.0.0.1', 1), 'server': ('127.0.0.1', 80)}
    received = False
    started = finished = False
    total = 0
    limit = MAX_AUDIO_BYTES if operation in ('audio', 'audio_head') else MAX_JSON_BYTES

    async def receive():
        nonlocal received
        if not received:
            received = True
            return {'type': 'http.request', 'body': payload, 'more_body': False}
        await asyncio.Event().wait()

    async def transmit(message):
        nonlocal started, finished, total
        if message['type'] == 'http.response.start' and not started:
            status = message.get('status')
            if type(status) is not int or not 100 <= status <= 599:
                raise PipeRequestError('Invalid response status')
            selected = {}
            for name, item in message.get('headers', []):
                lower = name.lower()
                if lower in _RESPONSE_HEADERS:
                    key = lower.decode('ascii')
                    if key in selected or len(item) > 1024:
                        raise PipeRequestError('Invalid response header')
                    selected[key] = item.decode('ascii')
            started = True
            emit({'status': status, 'headers': selected})
        elif message['type'] == 'http.response.body' and started and not finished:
            body = message.get('body', b'')
            if not isinstance(body, bytes):
                raise PipeRequestError('Invalid response body')
            total += len(body)
            if total > limit:
                raise PipeRequestError('Response body too large')
            for offset in range(0, len(body), CHUNK_BYTES):
                emit({'data': base64.b64encode(body[offset:offset + CHUNK_BYTES]).decode('ascii'), 'end': False})
            if not message.get('more_body', False):
                finished = True
                emit({'data': '', 'end': True})
        else:
            raise PipeRequestError('Invalid response sequence')

    await app(scope, receive, transmit)
    if not started or not finished:
        raise PipeRequestError('Incomplete response')
