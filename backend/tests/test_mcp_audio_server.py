import asyncio
import base64
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
import wave

import httpx
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError

from newsrs import mcp_audio_server as server
from newsrs import tracks
from newsrs.job_queue import JobSpec
from test_job_queue import fixture_queue

PLAYLIST_TOKEN = 'p' * 43
AUDIO_TOKEN = 'a' * 43
ID = '00000000-0000-0000-0000-000000000001'


def test_invalid_inputs_and_response_do_not_leak_tokens(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    with pytest.raises(ToolError): server.audio_read_chunk('../etc/passwd')
    with pytest.raises(ToolError): server.audio_read_chunk(ID, offset=1)
    real_client = httpx.Client
    seen = []
    def handler(request):
        seen.append(request.url)
        return httpx.Response(302, headers={'Location': 'http://example.org/private?token=' + AUDIO_TOKEN})
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError) as error: server.audio_read_chunk(ID)
    assert AUDIO_TOKEN not in str(error.value) and len(seen) == 1 and seen[0].host == '127.0.0.1'


def test_bad_range_or_changed_hash_are_rejected(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    real_client = httpx.Client
    digest = 'd' * 64
    def handler(request):
        assert request.headers['range'] == 'bytes=1-2'
        return httpx.Response(206, headers={'content-range': 'bytes 1-2/4', 'content-length': '2', 'etag': '"' + digest + '"'}, content=b'xx')
    monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError): server.audio_read_chunk(ID, offset=1, length=2, expected_sha256='e' * 64)


def test_incomplete_or_wrong_range_from_local_service_is_rejected(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    real_client = httpx.Client
    digest = 'd' * 64
    cases = [
        (200, {'content-range': 'bytes 0-1/4', 'content-length': '2', 'etag': '"' + digest + '"'}, b'xx'),
        (206, {'content-range': 'bytes 1-2/4', 'content-length': '2', 'etag': '"' + digest + '"'}, b'xx'),
        (206, {'content-range': 'bytes 0-1/4', 'content-length': '2', 'etag': '"' + digest + '"'}, b'x'),
        (206, {'content-range': 'bytes 0-1/4', 'content-length': '2', 'etag': '"' + digest + '"'}, b'xxx'),
        (206, {'content-range': 'bytes 0-1/4', 'content-length': '2', 'etag': '"' + digest + '"', 'content-encoding': 'gzip'}, b'xx'),
    ]
    for status, headers, body in cases:
        def handler(_): return httpx.Response(status, headers=headers, stream=httpx.ByteStream(body))
        monkeypatch.setattr(server.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
        with pytest.raises(ToolError): server.audio_read_chunk(ID, length=2)


def test_verified_audio_cache_reuses_hash_and_invalidates_after_same_size_edit(tmp_path, monkeypatch):
    from test_playlist import make_track
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'cache-audio')
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    entry = client.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()['entries'][0]['id']
    with tracks._verified_lock: tracks._verified_files.clear()
    actual_hash = hashlib.sha256; calls = []
    def count_hash():
        calls.append(1)
        return actual_hash()
    monkeypatch.setattr(tracks, 'sha256', count_hash)
    url = f'/api/v1/playlist/entries/{entry}/audio'
    assert client.get(url, headers={'Range': 'bytes=0-7'}).status_code == 206
    assert client.get(url, headers={'Range': 'bytes=8-15'}).status_code == 206
    assert len(calls) == 1
    path = tmp_path / 'music-artifacts' / f'{track}.wav'; old = path.stat()
    with path.open('r+b') as file:
        file.seek(-1, 2); value = file.read(1); file.seek(-1, 2); file.write(bytes([value[0] ^ 1]))
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert client.get(url, headers={'Range': 'bytes=0-7'}).status_code == 409
    assert len(calls) == 2
    engine.dispose()


def test_real_stdio_mcp_client_reassembles_approved_audio(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    job, _ = queue.enqueue('mcp-audio', JobSpec(spec.lyric_revision_id, 'yue2', 'test-model', 10, 42))
    lease = queue.claim()
    folder = tmp_path / 'music-artifacts'; folder.mkdir(mode=0o700)
    audio = folder / f'{job.id}.wav'
    with wave.open(str(audio), 'wb') as output:
        output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000); output.writeframes(b'\0\0\0\0' * 96000)
    original = audio.read_bytes(); digest = hashlib.sha256(original).hexdigest()
    queue.finish_artifact(job.id, lease.token, digest, {'bytes': len(original), 'frames': 96000, 'sample_rate': 48000, 'channels': 2, 'sample_width': 2})
    assert ordinary.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': job.id, 'expected_revision': 0}).json()['entries'][0]['id']
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
    env = os.environ.copy(); env.update(NEWSRS_AGENT_PLAYLIST_TOKEN=PLAYLIST_TOKEN, NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN)
    backend_dir = Path(__file__).resolve().parents[1]
    process = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--port', str(port)], cwd=backend_dir,
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/playlist', headers={'Authorization': 'Bearer ' + PLAYLIST_TOKEN}), timeout=1): pass
                break
            except URLError: time.sleep(0.05)
        else: raise AssertionError('Test service did not start')

        async def exercise():
            options = {'NEWSRS_AGENT_PLAYLIST_TOKEN': PLAYLIST_TOKEN, 'NEWSRS_AGENT_AUDIO_TOKEN': AUDIO_TOKEN,
                       'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}
            params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options, cwd=backend_dir)
            async with Client(params) as mcp:
                listed = await mcp.list_tools()
                assert {tool.name for tool in listed.tools} == {'playlist_list', 'audio_read_chunk'}
                playlist = await mcp.call_tool('playlist_list', {})
                assert not playlist.is_error and playlist.structured_content['entries'][0]['id'] == entry
                offset = 0; assembled = bytearray(); observed_digest = None; chunks = 0
                while offset is not None:
                    arguments = {'entry_id': entry, 'offset': offset}
                    if observed_digest: arguments['expected_sha256'] = observed_digest
                    result = await mcp.call_tool('audio_read_chunk', arguments)
                    assert not result.is_error
                    value = result.structured_content
                    assert value['sha256'] == digest and value['offset'] == offset and value['total_bytes'] == len(original)
                    assembled.extend(base64.b64decode(value['base64'], validate=True))
                    observed_digest = value['sha256']; offset = value['next_offset']; chunks += 1
                assert chunks == 2 and bytes(assembled) == original
                invalid = await mcp.call_tool('audio_read_chunk', {'entry_id': entry, 'offset': 1})
                assert invalid.is_error and AUDIO_TOKEN not in str(invalid.content)
                mismatch = await mcp.call_tool('audio_read_chunk', {'entry_id': entry, 'offset': 1, 'expected_sha256': 'f' * 64})
                assert mismatch.is_error
                too_large = await mcp.call_tool('audio_read_chunk', {'entry_id': entry, 'length': 262145})
                assert too_large.is_error
                assert ordinary.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
                assert (await mcp.call_tool('audio_read_chunk', {'entry_id': entry})).is_error
            restricted = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'],
                env={'NEWSRS_AGENT_PLAYLIST_TOKEN': PLAYLIST_TOKEN, 'NEWSRS_AGENT_AUDIO_TOKEN': '',
                     'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}, cwd=backend_dir)
            async with Client(restricted) as mcp:
                assert not (await mcp.call_tool('playlist_list', {})).is_error
                denied = await mcp.call_tool('audio_read_chunk', {'entry_id': entry})
                assert denied.is_error and PLAYLIST_TOKEN not in str(denied.content)
            wrong_scope = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'],
                env={'NEWSRS_AGENT_AUDIO_TOKEN': PLAYLIST_TOKEN, 'NEWSRS_AGENT_AUDIO_PORT': str(port), 'PYTHONPATH': str(backend_dir)}, cwd=backend_dir)
            async with Client(wrong_scope) as mcp:
                denied = await mcp.call_tool('audio_read_chunk', {'entry_id': entry})
                assert denied.is_error and PLAYLIST_TOKEN not in str(denied.content)
        asyncio.run(exercise())
    finally:
        process.terminate(); stdout, stderr = process.communicate(timeout=10); engine.dispose()
    assert PLAYLIST_TOKEN not in stdout + stderr and AUDIO_TOKEN not in stdout + stderr
