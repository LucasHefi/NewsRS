import asyncio
import base64
from hashlib import sha256
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from test_agent_audio_api import auth
from test_agent_backup_catalog import seed, TOKEN

BYTES = 'D' * 43


def test_chunk_scope_range_version_and_unsafe_files(tmp_path, monkeypatch):
    engine, _, api, directory, ids = seed(tmp_path, monkeypatch, 1)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_BYTES_TOKEN', BYTES)
    identifier = ids[0]; path = directory / (identifier + '.zip'); raw = path.read_bytes()
    endpoint = '/api/v1/backup-catalog/' + identifier + '/chunk'
    try:
        assert api.get(endpoint, headers=auth(TOKEN)).status_code == 403
        assert api.get('/api/v1/backup-catalog', headers=auth(BYTES)).status_code == 403
        first = api.get(endpoint, params={'length':5}, headers=auth(BYTES))
        assert first.status_code == 200 and first.headers['cache-control'] == 'private, no-store'
        value = first.json(); assert base64.b64decode(value['base64']) == raw[:5]
        assert value['chunk_sha256'] == sha256(raw[:5]).hexdigest() and value['next_offset'] == 5
        assert api.get(endpoint, params={'offset':5}, headers=auth(BYTES)).status_code == 422
        second = api.get(endpoint, params={'offset':5, 'expected_version':value['file_version']}, headers=auth(BYTES))
        assert base64.b64decode(second.json()['base64']) == raw[5:] and second.json()['next_offset'] is None
        assert api.get(endpoint, params={'offset':len(raw), 'expected_version':value['file_version']}, headers=auth(BYTES)).status_code == 416
        path.write_bytes(raw[:-1] + b'!')
        assert api.get(endpoint, params={'offset':5, 'expected_version':value['file_version']}, headers=auth(BYTES)).status_code == 409
        path.chmod(0o644); assert api.get(endpoint, headers=auth(BYTES)).status_code == 409
        path.chmod(0o600)
        alias = directory / (str(uuid4()) + '.zip'); os.link(path, alias)
        assert api.get(endpoint, headers=auth(BYTES)).status_code == 409
        alias.unlink(); path.unlink(); path.symlink_to('/etc/passwd')
        assert api.get(endpoint, headers=auth(BYTES)).status_code == 409
        assert api.get('/api/v1/backup-catalog/../chunk', headers=auth(BYTES)).status_code in (404, 405)
    finally:
        engine.dispose()


def test_change_during_chunk_is_rejected(tmp_path, monkeypatch):
    from newsrs import agent_backup_bytes
    engine, _, api, directory, ids = seed(tmp_path, monkeypatch, 1)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_BYTES_TOKEN', BYTES)
    path = directory / (ids[0] + '.zip'); original = os.pread
    def mutate(fd, length, offset):
        result = original(fd, length, offset)
        path.write_bytes(b'changed during the read')
        return result
    monkeypatch.setattr(agent_backup_bytes.os, 'pread', mutate)
    try:
        response = api.get('/api/v1/backup-catalog/' + ids[0] + '/chunk', headers=auth(BYTES))
        assert response.status_code == 409 and str(tmp_path) not in response.text
    finally:
        engine.dispose()


def test_chunk_model_and_bridge_validate_returned_data(monkeypatch):
    from mcp.server.mcpserver.exceptions import ToolError
    from newsrs import mcp_audio_server as bridge
    from newsrs.agent_backup_bytes import Chunk
    identifier = str(uuid4()); raw = b'12345'
    payload = {'backup_id':identifier, 'offset':0, 'total_bytes':5, 'file_version':'a'*64,
               'chunk_sha256':sha256(raw).hexdigest(), 'base64':base64.b64encode(raw).decode(), 'next_offset':None}
    result = Chunk.model_validate(payload)
    for bad in ({'chunk_sha256':'0'*64}, {'base64':'!!invalid!!'}, {'next_offset':1}, {'total_bytes':4}):
        with pytest.raises(ValueError): Chunk.model_validate({**payload, **bad})
    monkeypatch.setattr(bridge, '_json_response', lambda *args: result)
    with pytest.raises(ToolError): bridge.read_backup_chunk(identifier, 0, 4)
    with pytest.raises(ToolError): bridge.read_backup_chunk(str(uuid4()), 0, 5)
    with pytest.raises(ToolError): bridge.read_backup_chunk(identifier, 0, 5, 'b'*64)


def test_real_stdio_mcp_reads_archive_in_chunks(tmp_path, monkeypatch):
    from newsrs.backup_bundle import create_backup, restore_backup
    engine, _, _, directory, ids = seed(tmp_path, monkeypatch, 1)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_BYTES_TOKEN', BYTES)
    archive = directory / (ids[0] + '.zip')
    archive.unlink(); create_backup(tmp_path, archive)
    raw = archive.read_bytes()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    backend = Path(__file__).resolve().parents[1]; env = os.environ.copy(); env['PYTHONPATH'] = str(backend)
    service = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'newsrs.agent_audio_api:app', '--host', '127.0.0.1', '--port', str(port), '--no-proxy-headers'], cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if service.poll() is not None: raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/backup-catalog', headers=auth(TOKEN)), timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Agent service did not start')
        params = StdioServerParameters(command=sys.executable, args=['-m','newsrs.mcp_audio_server'], cwd=backend, env={
            'PYTHONPATH':str(backend), 'NEWSRS_AGENT_AUDIO_PORT':str(port), 'NEWSRS_AGENT_BACKUP_BYTES_TOKEN':BYTES,
            'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_BYTES'})
        async def exercise():
            async with Client(params) as mcp:
                assert {x.name for x in (await mcp.list_tools()).tools} == {'read_backup_chunk'}
                offset = 0; output = bytearray(); version = None
                while offset is not None:
                    args = {'backup_id':ids[0], 'offset':offset, 'length':65536}
                    if version: args['expected_version'] = version
                    part = await mcp.call_tool('read_backup_chunk', args)
                    assert not part.is_error, part
                    value = part.structured_content; version = value['file_version']
                    output.extend(base64.b64decode(value['base64'])); offset = value['next_offset']
                assert bytes(output) == raw
                received = tmp_path / 'received.zip'; received.write_bytes(output); received.chmod(0o600)
                restore_backup(received, tmp_path / 'restored-test')
                assert (tmp_path / 'restored-test' / 'newsrs.sqlite3').is_file()
                assert (await mcp.call_tool('read_backup_chunk', {'backup_id':ids[0], 'offset':1})).is_error
                assert (await mcp.call_tool('list_backup_catalog', {})).is_error
        asyncio.run(exercise())
    finally:
        service.terminate(); service.wait(timeout=10); engine.dispose()
