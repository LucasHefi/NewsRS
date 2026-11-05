#!/usr/bin/env python3
"""Disposable Windows experiment: scoped playlist ASGI calls over a named pipe.

The ASGI transport is in-process; only the test client communicates over the pipe.
This is not a production pipe server or a replacement for its security design.
"""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import sysconfig
import tempfile
import uuid

if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
        or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted'):
    raise SystemExit('Use only a disposable GitHub-hosted Windows runner.')

import pywintypes
import win32api
import win32con
import win32file
import win32pipe
import win32security
from windows_named_pipe_identity import peer_pid

LIMIT = 16384


def read_exact(handle, size):
    result = bytearray()
    while len(result) < size:
        _, data = win32file.ReadFile(handle, size - len(result))
        if not data:
            raise RuntimeError('Pipe ended early')
        result.extend(data)
    return bytes(result)


def receive(handle):
    size = struct.unpack('!I', read_exact(handle, 4))[0]
    if size > LIMIT:
        raise RuntimeError('Oversized test frame')
    return json.loads(read_exact(handle, size))


def send(handle, value):
    data = json.dumps(value, separators=(',', ':')).encode('utf-8')
    if len(data) > LIMIT:
        raise RuntimeError('Oversized test frame')
    win32file.WriteFile(handle, struct.pack('!I', len(data)) + data)


def client():
    cfg = json.loads(sys.stdin.readline())
    pipe = win32file.CreateFile(cfg['name'], win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                0, None, win32con.OPEN_EXISTING, 0, None)
    try:
        if read_exact(pipe, 1) != b'R' or peer_pid(pipe, 'GetNamedPipeServerProcessId') != cfg['server']:
            raise RuntimeError('Unexpected server identity')
        results = []
        requests = [
            ({}, False), ({'authorization': 'Bearer ' + cfg['audio']}, False),
            ({'authorization': 'Bearer ' + cfg['playlist']}, False),
            ({'authorization': 'Bearer ' + cfg['playlist'], 'origin': 'http://example.invalid'}, False),
            ({}, True), ({'authorization': 'Bearer ' + cfg['playlist']}, True),
            ({'authorization': 'Bearer ' + cfg['audio']}, True),
            ({'authorization': 'Bearer ' + cfg['audio'], 'range': 'bytes=0-31'}, True),
        ]
        for headers, audio_request in requests:
            send(pipe, {'headers': headers, 'audio': audio_request})
            result = receive(pipe)
            if result.get('chunks'):
                parts = [base64.b64decode(receive(pipe)['data'], validate=True) for _ in range(result['chunks'])]
                content = b''.join(parts)
                result['size'] = len(content)
                result['sha256'] = hashlib.sha256(content).hexdigest()
            results.append(result)
        if (results[6].get('sha256') != cfg['sha256'] or results[6].get('size') != cfg['size']
                or results[7].get('sha256') != cfg['range_sha256'] or results[7].get('size') != 32):
            raise RuntimeError('Transferred audio did not match the fixture')
        print(json.dumps(results), flush=True)
    finally:
        pipe.Close()


async def api_request(app, headers, audio_request, entry):
    import httpx
    # Explicitly supplied loopback address models the trusted local transport;
    # it does not prove the production transport's peer handling.
    transport = httpx.ASGITransport(app=app, client=('127.0.0.1', 1))
    async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1') as api:
        path = f'/api/v1/playlist/entries/{entry}/audio' if audio_request else '/api/v1/playlist'
        response = await api.get(path, headers=headers)
        if audio_request and response.status_code in (200, 206):
            return {'status': response.status_code}, response.content
        return {'status': response.status_code, 'body': response.json()}, None


def main():
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / 'backend'))
    from newsrs.migrate import upgrade_database
    with tempfile.TemporaryDirectory(prefix='nrs-pipe-', dir=os.environ['RUNNER_TEMP']) as directory:
        data = Path(directory) / 'data'
        data.mkdir()
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        for key in tuple(os.environ):
            if key.startswith('NEWSRS_AGENT_'):
                os.environ.pop(key)
        playlist, audio = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        os.environ['NEWSRS_AGENT_PLAYLIST_TOKEN'] = playlist
        os.environ['NEWSRS_AGENT_AUDIO_TOKEN'] = audio
        upgrade_database(data / 'newsrs.sqlite3')
        from synthetic_restore_fixture import populate
        from fastapi.testclient import TestClient
        from newsrs.main import app as ordinary_app
        fixture = populate(data)
        with TestClient(ordinary_app) as ordinary:
            decision = ordinary.post(f"/api/v1/tracks/{fixture['audio_id']}/decisions",
                                     json={'decision': 'approved', 'expected_sequence': 0})
            if decision.status_code != 201:
                raise RuntimeError('Fixture approval failed')
            added = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': fixture['audio_id'], 'expected_revision': 0})
            if added.status_code != 201:
                raise RuntimeError('Fixture playlist addition failed')
            entry = added.json()['entries'][0]['id']
        from newsrs.agent_audio_api import app
        name = r'\\.\pipe\newsrs-playlist-test-' + uuid.uuid4().hex
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
        finally:
            token.Close()
        security = pywintypes.SECURITY_ATTRIBUTES()
        security.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            'D:P(A;;GA;;;' + sid + ')(A;;GA;;;SY)', win32security.SDDL_REVISION_1)
        pipe = win32pipe.CreateNamedPipe(name, win32pipe.PIPE_ACCESS_DUPLEX | 0x00080000,
            win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT | 8,
            1, 4096, 4096, 1000, security)
        process = None
        try:
            bootstrap = ("import runpy,site,sys; site.addsitedir(sys.argv.pop(1)); "
                         "sys.argv[0]=sys.argv.pop(1); sys.path.insert(0,sys.argv.pop(1)); "
                         "runpy.run_path(sys.argv[0],run_name='__main__')")
            child_env = {key: value for key, value in os.environ.items()
                         if not key.startswith('NEWSRS_AGENT_') and key != 'NEWSRS_DATA_DIR'}
            process = subprocess.Popen([sys._base_executable, '-I', '-c', bootstrap,
                sysconfig.get_path('purelib'), __file__, str(Path(__file__).resolve().parent), '--client'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=child_env)
            process.stdin.write(json.dumps({'name': name, 'server': os.getpid(), 'playlist': playlist, 'audio': audio,
                'sha256': hashlib.sha256(fixture['audio']).hexdigest(), 'size': len(fixture['audio']),
                'range_sha256': hashlib.sha256(fixture['audio'][:32]).hexdigest()}) + '\n')
            process.stdin.close(); process.stdin = None
            try:
                win32pipe.ConnectNamedPipe(pipe, None)
            except pywintypes.error as exc:
                if exc.winerror != 535:
                    raise
            if peer_pid(pipe, 'GetNamedPipeClientProcessId') != process.pid:
                raise RuntimeError('Unexpected client identity')
            win32file.WriteFile(pipe, b'R')
            for _ in range(8):
                request = receive(pipe)
                response, content = asyncio.run(api_request(app, request['headers'], request['audio'], entry))
                if content is not None:
                    chunks = [content[offset:offset + 8192] for offset in range(0, len(content), 8192)]
                    response['chunks'] = len(chunks)
                send(pipe, response)
                if content is not None:
                    for chunk in chunks:
                        send(pipe, {'data': base64.b64encode(chunk).decode('ascii')})
            stdout, stderr = process.communicate(timeout=15)
            if process.returncode:
                raise RuntimeError('Client failed: ' + stderr[-1000:])
            responses = json.loads(stdout)
            statuses = [item['status'] for item in responses]
            if statuses != [401, 403, 200, 403, 401, 403, 200, 206] or len(responses[2]['body']['entries']) != 1:
                raise RuntimeError('Unexpected scoped results: ' + json.dumps(statuses))
            print(json.dumps({'separate_client': True, 'asgi_in_server': True,
                              'statuses': statuses, 'playlist_entries': 1,
                              'audio_bytes': responses[6]['size'], 'audio_sha256_matches': True,
                              'range_bytes': responses[7]['size'], 'range_sha256_matches': True}), flush=True)
        finally:
            pipe.Close()
            if process is not None and process.poll() is None:
                process.kill(); process.wait(timeout=10)


if __name__ == '__main__':
    if sys.argv[1:] == ['--client']:
        client()
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit('Unexpected argument')
