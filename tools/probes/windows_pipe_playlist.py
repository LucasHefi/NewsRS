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
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from newsrs.pipe_framing import read_frame, write_frame
from newsrs.windows_pipe_peer import require_pipe_peer
from newsrs.windows_audio_pipe_api import relay
from newsrs.windows_audio_pipe_client import AudioPipeClient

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
    return read_frame(lambda size: win32file.ReadFile(handle, size)[1])


def send(handle, value):
    def write(data):
        error, written = win32file.WriteFile(handle, data)
        if error:
            raise OSError('Windows pipe write did not complete')
        return written
    write_frame(write, value)


def client():
    cfg = json.loads(sys.stdin.readline())
    pipe = win32file.CreateFile(cfg['name'], win32con.GENERIC_READ | win32con.GENERIC_WRITE,
                                0, None, win32con.OPEN_EXISTING, 0, None)
    try:
        if read_exact(pipe, 1) != b'R':
            raise RuntimeError('Unexpected server identity')
        require_pipe_peer(int(pipe), cfg['server_handle'], peer='server')
        def write_bytes(data):
            error, written = win32file.WriteFile(pipe, data)
            if error: raise OSError('Windows pipe write did not complete')
            return written
        api = AudioPipeClient(lambda size: win32file.ReadFile(pipe, size)[1], write_bytes)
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
            digest = hashlib.sha256()
            size = chunks = 0
            small_body = bytearray()
            def consume(content):
                nonlocal size, chunks
                digest.update(content); size += len(content); chunks += 1
                if len(small_body) <= LIMIT: small_body.extend(content)
            request = {'headers': headers, 'operation': 'audio', 'entry_id': cfg['entry']} if audio_request else {'headers': headers, 'operation': 'playlist'}
            response = api.request(request, consume)
            result = {'status': response.status}
            if audio_request and response.status in (200, 206):
                result.update(size=size, sha256=digest.hexdigest(), chunks=chunks)
            else:
                if len(small_body) > LIMIT: raise RuntimeError('Unexpectedly large JSON response')
                result['body'] = json.loads(small_body)
            results.append(result)
        if (results[6].get('sha256') != cfg['sha256'] or results[6].get('size') != cfg['size']
                or results[7].get('sha256') != cfg['range_sha256'] or results[7].get('size') != 32):
            raise RuntimeError('Transferred audio did not match the fixture')
        def json_request(operation, token, body=None):
            message = {'operation': operation, 'headers': {'authorization': 'Bearer ' + token}}
            if body is not None: message['body'] = body
            data = bytearray()
            def consume(chunk):
                data.extend(chunk)
                if len(data) > LIMIT: raise RuntimeError('Unexpected large JSON result')
            response = api.request(message, consume)
            if response.status != 200: raise RuntimeError('Scoped request failed: ' + operation)
            return json.loads(data)
        rules = json_request('rules', cfg['playlist'])
        if not isinstance(rules.get('repeat'), bool): raise RuntimeError('Invalid playlist rules')
        lease = json_request('lease_acquire', cfg['playback'])
        token = lease['token']
        json_request('lease_heartbeat', cfg['playback'], {'token': token, 'entry_id': cfg['entry']})
        json_request('lease_release', cfg['playback'], {'token': token})
        # Disconnect during a subsequent full response. The server must stop
        # writing and release the test session rather than hang.
        send(pipe, {'headers': {'authorization': 'Bearer ' + cfg['audio']}, 'operation': 'audio', 'entry_id': cfg['entry']})
        if receive(pipe)['status'] != 200 or not receive(pipe)['data']:
            raise RuntimeError('Disconnect test did not start streaming')
        pipe.Close(); pipe = None
        print(json.dumps(results), flush=True)
    finally:
        if pipe is not None:
            pipe.Close()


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
        playlist, audio, playback = secrets.token_urlsafe(32), secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        os.environ['NEWSRS_AGENT_PLAYLIST_TOKEN'] = playlist
        os.environ['NEWSRS_AGENT_AUDIO_TOKEN'] = audio
        os.environ['NEWSRS_AGENT_PLAYBACK_TOKEN'] = playback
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
            server_handle = win32api.OpenProcess(0x1000 | 0x100000, True, os.getpid())
            try:
                startup = subprocess.STARTUPINFO()
                startup.lpAttributeList = {'handle_list': [int(server_handle)]}
                process = subprocess.Popen([sys._base_executable, '-I', '-c', bootstrap,
                    sysconfig.get_path('purelib'), __file__, str(Path(__file__).resolve().parent), '--client'],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=child_env,
                    close_fds=True, startupinfo=startup)
                inherited_server_handle = int(server_handle)
            finally:
                server_handle.Close()
            process.stdin.write(json.dumps({'name': name, 'server_handle': inherited_server_handle, 'playlist': playlist, 'audio': audio, 'playback': playback, 'entry': entry,
                'sha256': hashlib.sha256(fixture['audio']).hexdigest(), 'size': len(fixture['audio']),
                'range_sha256': hashlib.sha256(fixture['audio'][:32]).hexdigest()}) + '\n')
            process.stdin.close(); process.stdin = None
            try:
                win32pipe.ConnectNamedPipe(pipe, None)
            except pywintypes.error as exc:
                if exc.winerror != 535:
                    raise
            require_pipe_peer(int(pipe), int(process._handle), peer='client')
            win32file.WriteFile(pipe, b'R')
            for _ in range(12):
                request = receive(pipe)
                asyncio.run(relay(app, request, lambda frame: send(pipe, frame)))
            request = receive(pipe)
            try:
                asyncio.run(relay(app, request, lambda frame: send(pipe, frame)))
            except Exception as error:
                pending = [error]
                errors = []
                seen = set()
                while pending:
                    current = pending.pop()
                    if id(current) in seen:
                        continue
                    seen.add(id(current))
                    errors.append(getattr(current, 'winerror', None))
                    pending.extend(getattr(current, 'exceptions', ()))
                    if current.__cause__ is not None:
                        pending.append(current.__cause__)
                    if current.__context__ is not None and current.__context__ is not current.__cause__:
                        pending.append(current.__context__)
                if not any(code in (109, 232, 233) for code in errors):
                    raise
            else:
                raise RuntimeError('Client disconnect was not detected')
            stdout, stderr = process.communicate(timeout=15)
            if process.returncode:
                raise RuntimeError('Client failed: ' + stderr[-1000:])
            responses = json.loads(stdout)
            statuses = [item['status'] for item in responses]
            if (statuses != [401, 403, 200, 403, 401, 403, 200, 206]
                    or len(responses[2]['body']['entries']) != 1 or responses[6]['chunks'] < 2):
                raise RuntimeError('Unexpected scoped results: ' + json.dumps(statuses))
            print(json.dumps({'separate_client': True, 'asgi_in_server': True,
                              'statuses': statuses, 'playlist_entries': 1,
                              'audio_bytes': responses[6]['size'], 'audio_sha256_matches': True,
                              'audio_chunks': responses[6]['chunks'],
                              'client_disconnect_detected': True, 'playlist_rules_and_playback_lease': True,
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
