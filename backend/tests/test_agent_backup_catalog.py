import asyncio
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
from mcp.server.mcpserver.exceptions import ToolError
from newsrs import mcp_audio_server as bridge
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue

TOKEN = 'B' * 43
OTHER = 'C' * 43


def seed(tmp_path, monkeypatch, count=2):
    _, engine, _, _, ordinary, _, _, _, _ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_BACKUP_CATALOG_TOKEN', TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_ACTIVITY_TOKEN', OTHER)
    directory = tmp_path / 'backups'
    directory.mkdir(mode=0o700)
    ids = []
    for index in range(count):
        identifier = str(uuid4()); path = directory / (identifier + '.zip')
        path.write_bytes(b'synthetic archive metadata only'); path.chmod(0o600)
        os.utime(path, (1700000000 + index, 1700000000 + index))
        ids.append(identifier)
    return engine, ordinary, client(), directory, ids


def test_catalog_scopes_and_private_metadata(tmp_path, monkeypatch):
    engine, _, api, directory, ids = seed(tmp_path, monkeypatch)
    try:
        (directory / (str(uuid4()) + '.zip')).symlink_to(directory / (ids[0] + '.zip'))
        insecure = directory / (str(uuid4()) + '.zip'); insecure.write_bytes(b'x'); insecure.chmod(0o644)
        assert api.get('/api/v1/backup-catalog', headers=auth(OTHER)).status_code == 403
        assert api.get('/api/v1/backup-catalog').status_code == 401
        response = api.get('/api/v1/backup-catalog', headers=auth(TOKEN))
        assert response.status_code == 200, response.text
        assert response.headers['cache-control'] == 'private, no-store'
        result = response.json()
        assert [entry['id'] for entry in result['backups']] == ids[::-1]
        assert all(set(entry) == {'id', 'size', 'modified'} for entry in result['backups'])
        assert str(tmp_path) not in response.text and 'synthetic archive' not in response.text
        assert api.get('/api/v1/backup-catalog?offset=-1', headers=auth(TOKEN)).status_code == 422
    finally:
        engine.dispose()


def test_catalog_pagination(tmp_path, monkeypatch):
    engine, _, api, _, ids = seed(tmp_path, monkeypatch, 201)
    try:
        first = api.get('/api/v1/backup-catalog', headers=auth(TOKEN)).json()
        second = api.get('/api/v1/backup-catalog?offset=200', headers=auth(TOKEN)).json()
        assert first['next_offset'] == 200 and len(first['backups']) == 200
        assert second['next_offset'] is None and [x['id'] for x in second['backups']] == ids[:1]
    finally:
        engine.dispose()


def test_restore_catalog_is_scoped_paginated_and_does_not_expose_paths(tmp_path, monkeypatch):
    engine, _, api, _, _ = seed(tmp_path, monkeypatch, 0)
    root=tmp_path/'restores';root.mkdir(mode=0o700);ids=[]
    try:
        for index in range(201):
            identifier=str(uuid4());directory=root/identifier;directory.mkdir(mode=0o700)
            database=directory/'newsrs.sqlite3';database.write_bytes(b'synthetic, not a validated database');database.chmod(0o600)
            os.utime(database,(1700000000+index,1700000000+index));ids.append(identifier)
        (root/str(uuid4())).symlink_to(root/ids[0],target_is_directory=True)
        assert api.get('/api/v1/restore-catalog',headers=auth(OTHER)).status_code==403
        response=api.get('/api/v1/restore-catalog',headers=auth(TOKEN))
        assert response.status_code==200 and response.headers['cache-control']=='private, no-store'
        first=response.json(); assert first['next_offset']==200 and len(first['restores'])==200
        assert all(set(item)=={'id','modified'} for item in first['restores'])
        assert str(tmp_path) not in response.text and 'synthetic' not in response.text
        second=api.get('/api/v1/restore-catalog?offset=200',headers=auth(TOKEN)).json()
        assert second['next_offset'] is None and [item['id'] for item in second['restores']]==ids[:1]
        assert api.get('/api/v1/restore-catalog?offset=-1',headers=auth(TOKEN)).status_code==422
    finally:engine.dispose()


def test_bridge_rejects_mismatched_page(monkeypatch):
    from newsrs.agent_backup_catalog import Page
    monkeypatch.setattr(bridge, '_json_response', lambda *args: Page(backups=[], offset=1, next_offset=None))
    with pytest.raises(ToolError):
        bridge.list_backup_catalog(0)


def test_catalog_hides_backend_errors_and_rejects_bad_metadata(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from newsrs import backup_api
    engine, _, api, _, _ = seed(tmp_path, monkeypatch)
    try:
        def fail(**kwargs):
            raise HTTPException(409, f'private path {tmp_path}')
        monkeypatch.setattr(backup_api, 'list_backups', fail)
        response = api.get('/api/v1/backup-catalog', headers=auth(TOKEN))
        assert response.status_code == 409 and str(tmp_path) not in response.text
        assert 'no-store' in response.headers['cache-control']
        monkeypatch.setattr(backup_api, 'list_backups', lambda **kwargs: {
            'backups':[{'id':str(uuid4()), 'size':1, 'modified':float('inf')}], 'backup_offset':0, 'next_backup_offset':None})
        response = api.get('/api/v1/backup-catalog', headers=auth(TOKEN))
        assert response.status_code == 409 and 'inf' not in response.text
    finally:
        engine.dispose()


def test_real_stdio_mcp_scoped_catalog(tmp_path, monkeypatch):
    engine, _, _, _, ids = seed(tmp_path, monkeypatch)
    from newsrs.backup_bundle import create_backup,restore_backup
    archive=tmp_path/'test.zip';create_backup(tmp_path,archive)
    root=tmp_path/'restores';root.mkdir(mode=0o700);restored_id=str(uuid4());restore_backup(archive,root/restored_id)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    backend = Path(__file__).resolve().parents[1]
    env = os.environ.copy(); env['PYTHONPATH'] = str(backend)
    process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'newsrs.agent_audio_api:app', '--host', '127.0.0.1', '--port', str(port), '--no-proxy-headers'], cwd=backend, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/backup-catalog', headers=auth(TOKEN)), timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Agent service did not start')
        params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], cwd=backend, env={
            'PYTHONPATH':str(backend), 'NEWSRS_AGENT_AUDIO_PORT':str(port), 'NEWSRS_AGENT_BACKUP_CATALOG_TOKEN':TOKEN,
            'NEWSRS_MCP_ALLOWED_SCOPES':'BACKUP_CATALOG'})
        async def exercise():
            async with Client(params) as mcp:
                tools = (await mcp.list_tools()).tools
                assert {tool.name for tool in tools} == {'get_backup_upload_evidence', 'list_backup_uploads', 'get_backup_upload', 'get_backup_cleanup_policy', 'get_backup_cleanup', 'list_backup_catalog', 'list_backup_verification_leftovers', 'list_restored_datasets', 'get_backup_creation', 'get_backup_verify_context', 'get_backup_verification', 'get_backup_restore'} and all(tool.annotations.read_only_hint for tool in tools)
                result = await mcp.call_tool('list_backup_catalog', {})
                assert not result.is_error and [item['id'] for item in result.structured_content['backups']] == ids[::-1]
                restored=await mcp.call_tool('list_restored_datasets',{})
                assert not restored.is_error and [item['id'] for item in restored.structured_content['restores']]==[restored_id]
                assert str(tmp_path) not in str(restored.structured_content)
                assert (await mcp.call_tool('list_backup_catalog', {'offset':-1})).is_error
                assert (await mcp.call_tool('get_workflow_summary', {})).is_error
        asyncio.run(exercise())
    finally:
        process.terminate(); out, err = process.communicate(timeout=10); engine.dispose()
    assert TOKEN not in out + err and str(tmp_path) not in out + err
