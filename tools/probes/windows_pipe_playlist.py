#!/usr/bin/env python3
"""Disposable Windows experiment: scoped playlist ASGI calls over a named pipe.

The ASGI transport is in-process; only the test client communicates over the pipe.
This is not a production pipe server or a replacement for its security design.
"""
import asyncio
import base64
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import sysconfig
import tempfile
import struct
import threading
import time
import uuid
import wave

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
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend' / 'newsrs'))
from newsrs.pipe_framing import read_frame, write_frame
from newsrs.windows_pipe_peer import require_pipe_peer
from newsrs.windows_audio_pipe_api import relay
from newsrs.windows_audio_pipe_client import AudioPipeClient
from newsrs.windows_audio_pipe_wave import verified_wave
from sandbox_playback_lease import PipePlaybackLease
from sandbox_hls_bridge import HlsServer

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
        lease = PipePlaybackLease(api, cfg['playback'])
        lease.acquire()
        lease.report(cfg['entry'])
        if [item['id'] for item in results[2]['body']['entries']] != [cfg['entry'], cfg['entry2']]:
            raise RuntimeError('Unexpected synthetic playlist order')
        pcm = bytearray()
        for entry_id in (cfg['entry'], cfg['entry2']):
            with verified_wave(api, entry_id, cfg['audio'], 6 * 48000) as wav:
                while block := wav.readframes(8192): pcm.extend(block)
        ffmpeg = Path(os.environ['RUNNER_TEMP']) / 'newsrs-pipe-ffmpeg.exe'
        if (not ffmpeg.is_file() or hashlib.sha256(ffmpeg.read_bytes()).hexdigest()
                != '2ce797a0f88d7f067180338fb227f7b1928ea727bd9a4d7a1d022f7c52af71a3'):
            raise RuntimeError('Pinned test encoder is unavailable')
        encoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 's16le', '-ar', '48000', '-ac', '2', '-i', 'pipe:0',
                                  '-c:a', 'aac', '-b:a', '128k', '-f', 'mpegts', 'pipe:1'],
                                 input=pcm, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=True).stdout
        decoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
                                  '-f', 's16le', '-ac', '2', '-ar', '48000', 'pipe:1'],
                                 input=encoded, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=True).stdout
        if len(decoded) < 11 * 48000 * 4: raise RuntimeError('Encoded audio is unexpectedly short')
        def strength(start_seconds, frequency):
            samples = struct.unpack('<96000h', decoded[start_seconds * 48000 * 4:(start_seconds + 1) * 48000 * 4])
            real = imag = 0.0
            for index in range(48000):
                angle = 2 * math.pi * frequency * index / 48000
                real += samples[index * 2] * math.cos(angle); imag += samples[index * 2] * math.sin(angle)
            return math.hypot(real, imag)
        if strength(2, 440) < 10 * strength(2, 880) or strength(8, 880) < 10 * strength(8, 440):
            raise RuntimeError('Two synthetic tracks did not reach the encoder in order')
        results[0]['two_verified_tracks_encoded_in_order'] = True
        lease.close()
        live = HlsServer(0, None, cfg['audio'], cfg['playlist'], ffmpeg, playback_token=cfg['playback'])
        live.pipe_client = api
        live_thread = threading.Thread(target=live.serve_forever, daemon=True)
        live_thread.start()
        connection = http.client.HTTPConnection('127.0.0.1', live.server_port, timeout=35)
        try:
            connection.request('GET', '/live/audio.ts')
            response = connection.getresponse()
            if response.status != 200: raise RuntimeError('Live player did not start')
            live_data = bytearray()
            deadline = time.monotonic() + 14
            while time.monotonic() < deadline:
                block = response.read1(16384)
                if not block: raise RuntimeError('Live player ended early')
                live_data.extend(block)
        finally:
            connection.close()
            live.stopping.set()
            live.shutdown()
            if not live.live_done.wait(15): raise RuntimeError('Live player did not stop')
            live.server_close()
            live_thread.join(timeout=5)
        decoded = subprocess.run([str(ffmpeg), '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
                                  '-f', 's16le', '-ac', '2', '-ar', '48000', 'pipe:1'],
                                 input=live_data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=40, check=True).stdout
        if (len(decoded) < 9 * 48000 * 4 or strength(2, 440) < 10 * strength(2, 880)
                or strength(8, 880) < 10 * strength(8, 440)):
            raise RuntimeError('Live player did not encode both tracks in order')
        results[0]['live_player_two_tracks'] = True
        send(pipe, {'probe': 'live_done'})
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
        from newsrs.db import create_sqlite_engine
        from newsrs.job_queue import JobQueue
        from newsrs.main import app as ordinary_app
        fixture = populate(data)
        engine = create_sqlite_engine(data / 'newsrs.sqlite3')
        try:
            queue = JobQueue(engine)
            lease = queue.claim()
            if lease is None or lease.job.id != fixture['queued_id']:
                raise RuntimeError('Second synthetic track job was not available')
            second_audio = data / 'music-artifacts' / f'{lease.job.id}.wav'
            with wave.open(str(second_audio), 'wb') as output:
                output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000)
                output.writeframes(b''.join(struct.pack('<hh', *(int(6000 * math.sin(2 * math.pi * frequency * i / 48000))
                    for frequency in (880, 990))) for i in range(6 * 48000)))
            contents = second_audio.read_bytes()
            queue.finish_artifact(lease.job.id, lease.token, hashlib.sha256(contents).hexdigest(),
                {'bytes':len(contents), 'frames':6 * 48000, 'sample_rate':48000, 'channels':2, 'sample_width':2})
        finally:
            engine.dispose()
        with TestClient(ordinary_app) as ordinary:
            decision = ordinary.post(f"/api/v1/tracks/{fixture['audio_id']}/decisions",
                                     json={'decision': 'approved', 'expected_sequence': 0})
            if decision.status_code != 201:
                raise RuntimeError('Fixture approval failed')
            added = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': fixture['audio_id'], 'expected_revision': 0})
            if added.status_code != 201:
                raise RuntimeError('Fixture playlist addition failed')
            entry = added.json()['entries'][0]['id']
            decision = ordinary.post(f"/api/v1/tracks/{fixture['queued_id']}/decisions",
                                     json={'decision': 'approved', 'expected_sequence': 0})
            if decision.status_code != 201: raise RuntimeError('Second fixture approval failed')
            added = ordinary.post('/api/v1/playlist/entries', json={'artifact_id':fixture['queued_id'], 'expected_revision':1})
            if added.status_code != 201: raise RuntimeError('Second fixture playlist addition failed')
            entry2 = added.json()['entries'][1]['id']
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
            process.stdin.write(json.dumps({'name': name, 'server_handle': inherited_server_handle, 'playlist': playlist, 'audio': audio, 'playback': playback, 'entry': entry, 'entry2': entry2,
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
            while True:
                request = receive(pipe)
                if request == {'probe': 'live_done'}:
                    break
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
                    or len(responses[2]['body']['entries']) != 2 or responses[6]['chunks'] < 2
                    or responses[0].get('two_verified_tracks_encoded_in_order') is not True
                    or responses[0].get('live_player_two_tracks') is not True):
                raise RuntimeError('Unexpected scoped results: ' + json.dumps(statuses))
            print(json.dumps({'separate_client': True, 'asgi_in_server': True,
                              'statuses': statuses, 'playlist_entries': 2, 'two_verified_tracks_encoded_in_order': True, 'live_player_two_tracks': True,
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
