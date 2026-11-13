"""Optional single-user login for a loopback NewsRS server behind an SSH tunnel.

This is not a network-facing server, an OS security boundary, or multi-user IAM.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import deque
import getpass
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time
from urllib.parse import parse_qs

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from newsrs.local_ui_error import LocalUIError

_COOKIE = '__Host-newsrs-session'
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
_SESSION_REF = re.compile(r'[0-9a-f]{32}\Z', re.ASCII)
_N, _R, _P = 2**17, 8, 1
_MAXMEM = 160 * 1024 * 1024
_MAX_BODY = 4096
_IDLE = 30 * 60
_ABSOLUTE = 12 * 60 * 60
_attempts = 5
_log = logging.getLogger('newsrs.local_access')


def _password_bytes(value: str, *, creating=False) -> bytes:
    if not isinstance(value, str) or '\x00' in value:
        raise ValueError('Neplatné heslo.')
    data = value.encode('utf-8')
    if len(data) > 1024 or (creating and (len(value) < 15 or not value.strip())):
        raise ValueError('Zvolte heslo o délce alespoň 15 znaků a nejvýše 1024 bajtů.')
    return data


def _derive(value: bytes, salt: bytes) -> bytes:
    return hashlib.scrypt(value, salt=salt, n=_N, r=_R, p=_P, maxmem=_MAXMEM, dklen=32)


def _private_parent(path: Path) -> Path:
    if not sys.platform.startswith('linux') or not path.is_absolute() or not path.name:
        raise LocalUIError('Soubor přístupu vyžaduje úplnou cestu na Linuxu.')
    try:
        parent = path.parent.resolve(strict=True)
        info = parent.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise OSError
        # A writable ancestor without the sticky bit can replace a private
        # child directory. Sticky ancestors must retain our own child.
        child = parent
        for ancestor in parent.parents:
            ai = ancestor.stat(); ci = child.stat()
            if ai.st_uid not in (0, os.geteuid()):
                raise OSError
            if ai.st_mode & 0o022:
                if not ai.st_mode & stat.S_ISVTX or ci.st_uid != os.geteuid():
                    raise OSError
            child = ancestor
        return parent / path.name
    except (OSError, RuntimeError, ValueError):
        raise LocalUIError('Složka souboru přístupu musí být soukromá a bezpečně umístěná.') from None


def create_access_file(path: Path, password: str) -> None:
    target = _private_parent(path)
    salt = secrets.token_bytes(16)
    verifier = _derive(_password_bytes(password, creating=True), salt)
    payload = json.dumps({'version':1, 'algorithm':'scrypt', 'n':_N, 'r':_R, 'p':_P,
                          'salt':salt.hex(), 'verifier':verifier.hex()}, separators=(',', ':')).encode('ascii') + b'\n'
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, 'wb') as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
    except OSError:
        raise LocalUIError('Soubor přístupu nelze vytvořit; existující soubor se nepřepisuje.') from None


def load_access_file(path: Path):
    target = _private_parent(path)
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077
                    or info.st_nlink != 1 or info.st_size > 1024):
                raise ValueError
            data = json.loads(source.read(1025))
        if (not isinstance(data, dict) or set(data) != {'version','algorithm','n','r','p','salt','verifier'}
                or type(data['version']) is not int or data['version'] != 1 or data['algorithm'] != 'scrypt'
                or type(data['n']) is not int or data['n'] != _N or type(data['r']) is not int or data['r'] != _R
                or type(data['p']) is not int or data['p'] != _P
                or not isinstance(data['salt'], str) or not re.fullmatch('[0-9a-f]{32}', data['salt'])
                or not isinstance(data['verifier'], str) or not re.fullmatch('[0-9a-f]{64}', data['verifier'])):
            raise ValueError
        return bytes.fromhex(data['salt']), bytes.fromhex(data['verifier'])
    except (OSError, ValueError, UnicodeError, TypeError, RecursionError):
        raise LocalUIError('Soubor přístupu není platný nebo soukromý. Přístup nelze zapnout.') from None


class AccessControl:
    def __init__(self, salt: bytes, verifier: bytes, *, database: Path):
        self.salt = salt
        self.verifier = verifier
        self.database = database
        self._lock = threading.Lock()
        self._verify_slot = threading.BoundedSemaphore(1)
        self._attempts: deque[float] = deque()
        self._sessions: dict[bytes, tuple[float, float, str]] = {}
        self._generation = 0
        # Process-local identity prevents a snapshot from a previous server
        # instance ever authorizing a change after a restart.
        self._instance_id = secrets.token_hex(16)
        self._session_revision = 0
        self._last_limited_report = None

    def record(self, action: str, session_ref: str | None = None) -> bool:
        from newsrs.access_events import record_access_event
        return record_access_event(self.database, action, session_ref)

    def report_limited(self) -> bool:
        with self._lock:
            now = time.monotonic()
            if self._last_limited_report is not None and now - self._last_limited_report < 60:
                return False
            self._last_limited_report = now
            return True

    def verify(self, password: str) -> str:
        try:
            raw = _password_bytes(password)
        except (ValueError, UnicodeError):
            raw = b''
        with self._lock:
            now = time.monotonic()
            while self._attempts and now - self._attempts[0] >= 60:
                self._attempts.popleft()
            if len(self._attempts) >= _attempts:
                _log.warning('Login temporarily limited')
                return 'limited'
            self._attempts.append(now)
        if not self._verify_slot.acquire(blocking=False):
            return 'limited'
        try:
            valid = hmac.compare_digest(_derive(raw, self.salt), self.verifier)
        except (ValueError, OSError, MemoryError):
            _log.warning('Login verification unavailable')
            return 'unavailable'
        finally:
            self._verify_slot.release()
        _log.info('Login %s', 'accepted' if valid else 'rejected')
        return 'accepted' if valid else 'rejected'

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def issue(self, expected_generation: int) -> tuple[str, str] | None:
        token = secrets.token_urlsafe(32)
        session_ref = secrets.token_hex(16)  # Audit correlation only, never an authentication credential.
        with self._lock:
            now = time.monotonic()
            self._purge(now)
            if expected_generation != self._generation or len(self._sessions) >= 20:
                return None
            self._sessions[hashlib.sha256(token.encode('ascii')).digest()] = (now, now, session_ref)
            self._session_revision += 1
        return token, session_ref

    def _purge(self, now: float):
        removed = False
        for key, (created, last, _) in list(self._sessions.items()):
            if now - created >= _ABSOLUTE or now - last >= _IDLE or now < created or now < last:
                del self._sessions[key]
                removed = True
        if removed:
            self._session_revision += 1

    def authorized(self, token: str | None, *, touch: bool = False) -> bool:
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return False
        digest = hashlib.sha256(token.encode('ascii')).digest()
        with self._lock:
            now = time.monotonic()
            self._purge(now)
            current = self._sessions.get(digest)
            if current is None:
                return False
            if touch:
                self._sessions[digest] = (current[0], now, current[2])
            return True

    def revoke(self, token: str | None) -> str | None:
        if isinstance(token, str) and _TOKEN.fullmatch(token):
            with self._lock:
                entry = self._sessions.pop(hashlib.sha256(token.encode('ascii')).digest(), None)
                if entry:
                    self._session_revision += 1
                return entry[2] if entry else None
        return None

    def revoke_all(self, token: str | None) -> list[str] | None:
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return None
        digest = hashlib.sha256(token.encode('ascii')).digest()
        with self._lock:
            self._purge(time.monotonic())
            if digest not in self._sessions:
                return None
            references = [entry[2] for entry in self._sessions.values()]
            self._sessions.clear()
            self._generation += 1
            self._session_revision += 1
            return references

    def agent_snapshot(self, token: str | None) -> dict | None:
        """Capture a credential-free snapshot only for a live local session.

        The version tracks membership, not changing age/idle counters. It is
        meaningful only for this process and must not be treated as live after
        the snapshot was taken.
        """
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return None
        digest = hashlib.sha256(token.encode('ascii')).digest()
        with self._lock:
            now = time.monotonic()
            self._purge(now)
            if digest not in self._sessions:
                return None
            return {'instance_id': self._instance_id, 'revision': self._session_revision,
                    'sessions': [{'id': ref, 'age_seconds': int(now - created),
                                  'idle_seconds': int(now - last)}
                                 for created, last, ref in self._sessions.values()]}

    def agent_revoke_other(self, token: str | None, reference: str, instance_id: str, revision: int) -> str:
        """Atomically check a snapshot and revoke another authenticated session."""
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            return 'unauthorized'
        if (not isinstance(reference, str) or not _SESSION_REF.fullmatch(reference)
                or not isinstance(instance_id, str) or not _SESSION_REF.fullmatch(instance_id)
                or type(revision) is not int or revision < 0):
            return 'invalid'
        digest = hashlib.sha256(token.encode('ascii')).digest()
        with self._lock:
            self._purge(time.monotonic())
            if digest not in self._sessions:
                return 'unauthorized'
            if instance_id != self._instance_id or revision != self._session_revision:
                return 'stale'
            for key, (_, _, ref) in self._sessions.items():
                if ref == reference:
                    if key == digest:
                        return 'current'
                    del self._sessions[key]
                    self._session_revision += 1
                    return 'revoked'
            return 'missing'

    def sessions(self, token: str | None) -> list[dict] | None:
        if not isinstance(token, str) or not _TOKEN.fullmatch(token): return None
        digest = hashlib.sha256(token.encode('ascii')).digest()
        with self._lock:
            now = time.monotonic()
            self._purge(now)
            if digest not in self._sessions: return None
            return [{'id': ref, 'current': key == digest, 'age_seconds': int(now - created),
                     'idle_seconds': int(now - last)}
                    for key, (created, last, ref) in self._sessions.items()]

    def revoke_other(self, token: str | None, reference: str) -> str:
        if not isinstance(token, str) or not _TOKEN.fullmatch(token): return 'unauthorized'
        digest = hashlib.sha256(token.encode('ascii')).digest()
        with self._lock:
            self._purge(time.monotonic())
            if digest not in self._sessions: return 'unauthorized'
            for key, (_, _, ref) in self._sessions.items():
                if ref == reference:
                    if key == digest: return 'current'
                    del self._sessions[key]
                    self._session_revision += 1
                    return 'revoked'
            return 'missing'


def _headers():
    return {'Cache-Control':'no-store', 'Pragma':'no-cache', 'X-Content-Type-Options':'nosniff',
            'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            'X-Frame-Options':'DENY', 'Referrer-Policy':'same-origin'}


def _login_page(message='', status=200):
    # All messages are fixed literals. Never echo credentials or submitted URLs.
    body = '''<!doctype html><html lang="cs"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Přihlášení do NewsRS</title><style>body{font:16px system-ui;background:#111827;color:#f9fafb;margin:3rem auto;padding:0 1rem;max-width:28rem}label,input,button{display:block;width:100%;box-sizing:border-box;margin-top:1rem}input,button{font:inherit;padding:.7rem}button{cursor:pointer}</style>
<h1>Přihlášení do NewsRS</h1><p>Pro přístup zadejte heslo, které bylo nastaveno na počítači s NewsRS.</p>''' + (f'<p role="alert">{message}</p>' if message else '') + '''
<form method="post" action="/auth/login"><label for="password">Heslo</label><input id="password" name="password" type="password" autocomplete="current-password" required maxlength="1024" autofocus><button type="submit">Přihlásit se</button></form></html>'''
    return HTMLResponse(body, status_code=status, headers=_headers())


async def handle_access(request, control: AccessControl):
    path, method = request.url.path, request.method
    if path == '/api/v1/health' and method == 'GET':
        return None
    # A dedicated localhost name keeps the session cookie away from ordinary
    # 127.0.0.1/localhost services. Cookies are not isolated by port.
    if request.headers.getlist('host') != ['newsrs.localhost:18765']:
        return JSONResponse({'detail':'Pro přihlášení otevřete http://newsrs.localhost:18765/.'}, status_code=403, headers={'Cache-Control':'no-store'})
    if path == '/auth/login' and method == 'GET':
        return _login_page()
    if path == '/auth/login' and method == 'POST':
        if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/x-www-form-urlencoded':
            return _login_page('Přihlášení se nezdařilo.', 400)
        chunks = bytearray()
        try:
            async for chunk in request.stream():
                chunks.extend(chunk)
                if len(chunks) > _MAX_BODY:
                    return _login_page('Přihlášení se nezdařilo.', 413)
            form = parse_qs(chunks.decode('utf-8'), keep_blank_values=True, strict_parsing=True, max_num_fields=1)
            if set(form) != {'password'} or len(form['password']) != 1:
                raise ValueError
            generation = control.generation()
            outcome = await asyncio.to_thread(control.verify, form['password'][0])
        except (UnicodeError, ValueError):
            return _login_page('Přihlášení se nezdařilo.', 400)
        if outcome != 'accepted':
            if outcome == 'unavailable':
                await asyncio.to_thread(control.record, 'login_error')
                return _login_page('Heslo nyní nelze ověřit. Zkuste to později.', 503)
            if outcome == 'rejected' or control.report_limited():
                await asyncio.to_thread(control.record, 'login_rejected' if outcome == 'rejected' else 'login_limited')
            return _login_page('Přihlášení se nezdařilo. Zkontrolujte heslo a zkuste to později.', 429 if outcome == 'limited' else 401)
        control.revoke(request.cookies.get(_COOKIE))
        issued = control.issue(generation)
        if issued is None:
            return _login_page('Přihlášení se nezdařilo. Zkuste to později.', 503)
        token, session_ref = issued
        if not await asyncio.to_thread(control.record, 'login_accepted', session_ref):
            control.revoke(token)
            return _login_page('Přihlášení nelze dokončit: záznam přístupu není dostupný.', 503)
        response = RedirectResponse('/', status_code=303, headers=_headers())
        response.set_cookie(_COOKIE, token, path='/', secure=True, httponly=True, samesite='strict')
        return response
    token = request.cookies.get(_COOKIE)
    if not control.authorized(token, touch=(path == '/auth/activity' and method == 'POST')):
        if method in ('GET','HEAD') and not path.startswith(('/api/', '/auth/')):
            return RedirectResponse('/auth/login', status_code=303, headers=_headers())
        return JSONResponse({'detail':'Přihlášení vypršelo nebo chybí. Otevřete přihlašovací stránku.'}, status_code=401, headers={'Cache-Control':'no-store'})
    if path == '/auth/status' and method == 'GET':
        return JSONResponse({'enabled':True}, headers={'Cache-Control':'no-store'})
    if path == '/auth/activity' and method == 'POST':
        return JSONResponse({'active':True}, headers={'Cache-Control':'no-store'})
    if path == '/auth/sessions' and method == 'GET':
        sessions = control.sessions(token)
        if sessions is None:
            return JSONResponse({'detail':'Přihlášení vypršelo nebo chybí.'}, status_code=401, headers={'Cache-Control':'no-store'})
        return JSONResponse({'sessions':sessions}, headers={'Cache-Control':'no-store'})
    if path == '/auth/sessions/revoke' and method == 'POST':
        if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
            return JSONResponse({'detail':'Neplatný požadavek.'}, status_code=400, headers={'Cache-Control':'no-store'})
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 1024:
                return JSONResponse({'detail':'Neplatný požadavek.'}, status_code=413, headers={'Cache-Control':'no-store'})
        try:
            data = json.loads(body)
            if (not isinstance(data, dict) or set(data) != {'id'} or not isinstance(data['id'], str)
                    or not _SESSION_REF.fullmatch(data['id'])): raise ValueError
        except (ValueError, UnicodeError, RecursionError):
            return JSONResponse({'detail':'Neplatný požadavek.'}, status_code=400, headers={'Cache-Control':'no-store'})
        result = control.revoke_other(token, data['id'])
        if result != 'revoked':
            return JSONResponse({'detail':'Relaci nelze ukončit; obnovte seznam.'}, status_code=401 if result == 'unauthorized' else 409,
                                headers={'Cache-Control':'no-store'})
        recorded = await asyncio.to_thread(control.record, 'logout', data['id'])
        return JSONResponse({'revoked':True, 'recorded':recorded}, status_code=200 if recorded else 503,
                            headers={'Cache-Control':'no-store'})
    if path == '/auth/logout-all' and method == 'POST':
        references = control.revoke_all(token)
        if references is None:
            return JSONResponse({'detail':'Přihlášení vypršelo nebo chybí.'}, status_code=401, headers={'Cache-Control':'no-store'})
        recorded = True
        for reference in references:
            if not await asyncio.to_thread(control.record, 'logout', reference):
                recorded = False
        response = JSONResponse({'logged_out':True, 'recorded':recorded}, status_code=200 if recorded else 503,
                                headers={'Cache-Control':'no-store'})
        response.delete_cookie(_COOKIE, path='/', secure=True, httponly=True, samesite='strict')
        return response
    if path == '/auth/logout' and method == 'POST':
        session_ref = control.revoke(token)
        recorded = bool(session_ref) and await asyncio.to_thread(control.record, 'logout', session_ref)
        response = JSONResponse({'logged_out':True, 'recorded':recorded}, status_code=200 if recorded else 503,
                                headers={'Cache-Control':'no-store'})
        response.delete_cookie(_COOKIE, path='/', secure=True, httponly=True, samesite='strict')
        _log.info('Session logged out')
        return response
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description='Vytvořit soukromý soubor pro volitelné přihlášení NewsRS na Linuxu.')
    parser.add_argument('path', type=Path, help='Úplná cesta k novému souboru v soukromé existující složce.')
    args = parser.parse_args()
    if not sys.stdin.isatty():
        print('Nastavení hesla vyžaduje interaktivní terminál.', file=sys.stderr)
        return 2
    try:
        first = getpass.getpass('Nové heslo (alespoň 15 znaků): ')
        second = getpass.getpass('Zopakujte heslo: ')
        if not hmac.compare_digest(first.encode('utf-8'), second.encode('utf-8')):
            raise ValueError('Hesla se neshodují.')
        create_access_file(args.path, first)
        print('Soubor přístupu byl vytvořen. Heslo si bezpečně uschovejte.')
        return 0
    except (LocalUIError, ValueError, OSError, EOFError, KeyboardInterrupt):
        print('Nastavení přístupu nebylo dokončeno. Zkontrolujte heslo i soukromou cílovou složku a případný soubor.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
