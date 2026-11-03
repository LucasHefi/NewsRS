"""Opt-in, loopback-only, scope-limited API for playlist and approved audio.

Run with ``python -m newsrs.agent_audio_api``. This does not protect or
replace the ordinary development API, nor is it a remote-access gateway.
"""
from hmac import compare_digest
import ipaddress
import os
import re
import signal
import socket
import sys
import tempfile
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from newsrs.feeds import session_for_request
from newsrs.playlist import get_playlist, playlist_audio

app = FastAPI(title='NewsRS local agent audio', docs_url=None, redoc_url=None, openapi_url=None)
app.state.unix_listener = False
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]'])
TOKEN_PATTERN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
TOKENS = {'playlist': 'NEWSRS_AGENT_PLAYLIST_TOKEN', 'audio': 'NEWSRS_AGENT_AUDIO_TOKEN'}


@app.middleware('http')
async def local_transport(request: Request, call_next):
    # The supported launcher disables proxy headers and listens on 127.0.0.1.
    # Forwarding or browser access is deliberately not supported here.
    try:
        peer = ipaddress.ip_address(request.client.host if request.client else '')
    except ValueError:
        peer = None
    forwarded = any(name.lower() == b'forwarded' or name.lower().startswith(b'x-forwarded-') for name, _ in request.scope['headers'])
    # A peer address is absent on uvicorn's Unix socket. Accept that only when
    # this process was started by the dedicated private-socket launcher.
    unix_peer = request.client is None and app.state.unix_listener
    if (not unix_peer and (peer is None or not peer.is_loopback)) or forwarded or 'origin' in request.headers:
        return JSONResponse(status_code=403, content={'detail': 'Přístup není povolen.'}, headers={'Cache-Control': 'no-store'})
    response = await call_next(request)
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


def _authorized(request: Request, scope: str):
    configured = {name: os.environ.get(env_name) for name, env_name in TOKENS.items()}
    # Misconfiguration must not accidentally create shared, predictable or
    # partially usable identities. A scope may deliberately be absent.
    if any(value is not None and TOKEN_PATTERN.fullmatch(value) is None for value in configured.values()):
        raise HTTPException(503, 'Přístupové oprávnění není správně nastavené.')
    first, second = configured.values()
    if first is not None and second is not None and compare_digest(first, second):
        raise HTTPException(503, 'Přístupové oprávnění není správně nastavené.')
    expected = configured[scope]
    if expected is None:
        raise HTTPException(503, 'Požadované oprávnění není nastavené.')
    headers = request.headers.getlist('authorization')
    scheme, separator, token = headers[0].partition(' ') if len(headers) == 1 else ('', '', '')
    if scheme.lower() != 'bearer' or separator != ' ':
        raise HTTPException(401, 'Přístupové oprávnění chybí nebo není platné.', headers={'WWW-Authenticate': 'Bearer'})
    if TOKEN_PATTERN.fullmatch(token) is None:
        raise HTTPException(401, 'Přístupové oprávnění chybí nebo není platné.', headers={'WWW-Authenticate': 'Bearer'})
    other = configured['audio' if scope == 'playlist' else 'playlist']
    expected_match = compare_digest(token, expected)
    other_match = compare_digest(token, other if other is not None else '!' * 43)
    if expected_match:
        return
    if other is not None and other_match:
        raise HTTPException(403, 'Oprávnění pro tuto operaci chybí.')
    raise HTTPException(401, 'Přístupové oprávnění chybí nebo není platné.', headers={'WWW-Authenticate': 'Bearer'})


def playlist_permission(request: Request):
    _authorized(request, 'playlist')


def audio_permission(request: Request):
    _authorized(request, 'audio')


@app.get('/api/v1/playlist', dependencies=[Depends(playlist_permission)])
def read_playlist(session: Session = Depends(session_for_request)):
    return get_playlist(session)


@app.api_route('/api/v1/playlist/entries/{entry_id}/audio', methods=['GET', 'HEAD'], dependencies=[Depends(audio_permission)])
def read_audio(entry_id: str, request: Request, session: Session = Depends(session_for_request)):
    return playlist_audio(entry_id, request, session)


if __name__ == '__main__':
    import argparse
    import secrets
    import uvicorn
    parser = argparse.ArgumentParser(description='Oddělené lokální API pro playlist a schválené audio.')
    parser.add_argument('--generate-token', action='store_true', help='Vygenerovat nový náhodný token na standardní výstup a skončit.')
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument('--port', type=int, default=18766, help='Místní port (výchozí 18766).')
    transport.add_argument('--unix', action='store_true', help='Místo TCP vytvořit soukromý unixový socket.')
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('Port musí být mezi 1 a 65535.')
    if args.generate_token and args.unix:
        parser.error('Generování tokenu nelze kombinovat se socketem.')
    if args.generate_token:
        print(secrets.token_urlsafe(32))
    elif args.unix:
        if not sys.platform.startswith('linux'):
            parser.error('Unixový režim je zatím podporován pouze na Linuxu.')
        # Never bind over a caller-supplied path or an existing socket.
        with tempfile.TemporaryDirectory(prefix='newsrs-audio-') as directory:
            path = Path(directory) / 'audio.sock'
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(path))
                os.chmod(path, 0o600)
                listener.listen(16)
                app.state.unix_listener = True
                print(str(path), flush=True)
                config = uvicorn.Config(app, proxy_headers=False, access_log=False, log_level='warning')
                # Uvicorn re-raises captured SIGTERM after shutting down; keep
                # it from bypassing the temporary-directory cleanup.
                previous = signal.signal(signal.SIGTERM, lambda _signal, _frame: None)
                try:
                    try:
                        uvicorn.Server(config).run(sockets=[listener])
                    except KeyboardInterrupt:
                        pass
                finally:
                    signal.signal(signal.SIGTERM, previous)
    else:
        uvicorn.run(app, host='127.0.0.1', port=args.port, proxy_headers=False, access_log=False)
