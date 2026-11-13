import asyncio
from dataclasses import replace
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from newsrs.model_catalog import MODEL_IDS, REVISION
from newsrs import agent_model_removal_context as removal
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue

TOKEN = 'R' * 43
OTHER = 'Q' * 43
MODEL = 'yue2-3b-q8_0'


def setup(tmp_path, monkeypatch):
    _, engine, queue, spec, local, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_MODEL_REMOVAL_READ_TOKEN', TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_MODELS_READ_TOKEN', OTHER)
    return engine, queue, spec, local, client()


def model_path(tmp_path):
    directory = tmp_path
    for component in ('models','yue2-gguf',REVISION):
        directory = directory / component; directory.mkdir(mode=0o700)
    return directory / MODEL_IDS[MODEL].name


def test_scoped_read_observes_file_and_queued_jobs_without_mutation(tmp_path, monkeypatch):
    engine, queue, spec, local, agent = setup(tmp_path, monkeypatch)
    path = '/api/v1/models/managed-removal-context/' + MODEL
    try:
        assert agent.get(path, headers=auth(OTHER)).status_code == 403
        missing = agent.get(path, headers=auth(TOKEN))
        assert missing.status_code == 200 and missing.json()['state'] == 'absent'
        assert not (tmp_path / 'models').exists()
        model = model_path(tmp_path); model.write_bytes(b'synthetic model'); model.chmod(0o600)
        present = agent.get(path, headers=auth(TOKEN))
        value = present.json()
        assert value['state'] == 'present' and value['size_bytes'] == 15 and len(value['identity']) == 64
        assert value['active_jobs'] is False and str(tmp_path) not in present.text
        queue.enqueue('synthetic-model-job', replace(spec,engine='yue2',model=MODEL))
        assert agent.get(path, headers=auth(TOKEN)).json()['active_jobs'] is True
        model.chmod(0o644)
        unsafe = agent.get(path, headers=auth(TOKEN)).json()
        assert unsafe['state'] == 'unsafe' and unsafe['identity'] is None and unsafe['size_bytes'] is None
        model.unlink(); model.symlink_to('/etc/passwd')
        assert agent.get(path, headers=auth(TOKEN)).json()['state'] == 'unsafe'
        assert agent.get('/api/v1/models/managed-removal-context/invalid', headers=auth(TOKEN)).status_code == 422
    finally:
        local.close(); agent.close(); engine.dispose()


def test_real_stdio_mcp_removal_context_and_scope(tmp_path, monkeypatch):
    engine, _, _, local, agent = setup(tmp_path, monkeypatch)
    model = model_path(tmp_path); model.write_bytes(b'synthetic'); model.chmod(0o600)
    with socket.socket() as sock: sock.bind(('127.0.0.1',0)); port = sock.getsockname()[1]
    backend = Path(__file__).resolve().parents[1]; env = os.environ.copy(); env['PYTHONPATH'] = str(backend)
    process = subprocess.Popen([sys.executable,'-m','uvicorn','newsrs.agent_audio_api:app','--host','127.0.0.1','--port',str(port),'--no-proxy-headers'],
                               cwd=backend,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            if process.poll() is not None: raise AssertionError('Agent service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/models/managed-removal-context/{MODEL}',headers=auth(TOKEN)),timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Agent service unavailable')
        params = StdioServerParameters(command=sys.executable,args=['-m','newsrs.mcp_audio_server'],cwd=backend,
            env={'PYTHONPATH':str(backend),'NEWSRS_AGENT_AUDIO_PORT':str(port),'NEWSRS_AGENT_MODEL_REMOVAL_READ_TOKEN':TOKEN,
                 'NEWSRS_MCP_ALLOWED_SCOPES':'MODEL_REMOVAL_READ'})
        async def scenario():
            async with Client(params) as mcp:
                assert {item.name for item in (await mcp.list_tools()).tools} == {'get_managed_model_removal_context','get_model_removal_policy','get_model_removal_request'}
                result = await mcp.call_tool('get_managed_model_removal_context',{'model':MODEL})
                assert not result.is_error and result.structured_content['state'] == 'present'
                first = result.structured_content['identity']
                model.write_bytes(b'changed synthetic'); model.chmod(0o600)
                second = await mcp.call_tool('get_managed_model_removal_context',{'model':MODEL})
                assert second.structured_content['identity'] != first and second.structured_content['size_bytes'] == len(b'changed synthetic')
                assert (await mcp.call_tool('get_managed_model_removal_context',{'model':'invalid'})).is_error
        asyncio.run(scenario())
    finally:
        process.terminate(); process.wait(timeout=10); local.close(); agent.close(); engine.dispose()


def test_file_replaced_during_observation_is_not_reported_present(tmp_path, monkeypatch):
    engine, _, _, local, agent = setup(tmp_path, monkeypatch)
    model = model_path(tmp_path); model.write_bytes(b'first'); model.chmod(0o600)
    replacement = model.with_name('replacement'); replacement.write_bytes(b'second'); replacement.chmod(0o600)
    original = removal._open_owned
    def swap(directory, name, flags):
        opened = original(directory, name, flags)
        os.replace(replacement, model)
        return opened
    monkeypatch.setattr(removal, '_open_owned', swap)
    try:
        result = agent.get('/api/v1/models/managed-removal-context/' + MODEL, headers=auth(TOKEN))
        assert result.status_code == 200 and result.json()['state'] == 'unavailable'
        assert result.json()['identity'] is None and result.json()['size_bytes'] is None
    finally:
        local.close(); agent.close(); engine.dispose()
