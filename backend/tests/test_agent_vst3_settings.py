import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from fastapi.testclient import TestClient
from newsrs.main import app
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue
from test_vst3_settings import CLASS, SIGNATURE, payload

TOKEN = 'v' * 43


def test_saved_settings_scope_and_actual_stdio_client(tmp_path, monkeypatch):
    _, engine, _, _, ui, *_ = fixture_queue(tmp_path, monkeypatch)
    ui = TestClient(app, client=('127.0.0.1', 1234))
    monkeypatch.setenv('NEWSRS_AGENT_VST3_SETTINGS_READ_TOKEN', TOKEN)
    setting = ui.post('/api/v1/vst3/settings', json=payload()).json()
    assert ui.post('/api/v1/vst3/settings', json=payload(name='Jiný', class_id='F' * 32)).status_code == 201
    agent = client()
    path = '/api/v1/vst3-settings'
    query = {'snapshot_signature': SIGNATURE, 'class_id': CLASS}
    try:
        assert agent.get(path, params=query).status_code == 401
        response = agent.get(path, params=query, headers=auth(TOKEN))
        assert response.status_code == 200 and response.json()['items'] == [setting]
        assert agent.get(path, params={**query, 'class_id': 'f' * 32}, headers=auth(TOKEN)).status_code == 422
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
        backend = Path(__file__).resolve().parents[1]
        env = os.environ.copy(); env['PYTHONPATH'] = str(backend)
        service = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'newsrs.agent_audio_api:app', '--host', '127.0.0.1', '--port', str(port), '--no-proxy-headers'], cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(150):
                if service.poll() is not None: raise AssertionError('Agent service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{port}{path}?snapshot_signature={SIGNATURE}&class_id={CLASS}', headers=auth(TOKEN)), timeout=1): pass
                    break
                except URLError: time.sleep(.05)
            else: raise AssertionError('Agent service unavailable')
            params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], cwd=backend, env={'PYTHONPATH': str(backend), 'NEWSRS_AGENT_AUDIO_PORT': str(port), 'NEWSRS_AGENT_VST3_SETTINGS_READ_TOKEN': TOKEN, 'NEWSRS_MCP_ALLOWED_SCOPES': 'VST3_SETTINGS_READ'})
            async def scenario():
                async with Client(params) as mcp:
                    tools = await mcp.list_tools()
                    assert {tool.name for tool in tools.tools} == {'list_vst3_settings', 'get_vst3_setting', 'get_vst3_setting_request'}
                    result = await mcp.call_tool('list_vst3_settings', query)
                    assert not result.is_error and result.structured_content['items'] == [setting]
            asyncio.run(scenario())
        finally:
            service.terminate(); service.wait(timeout=10)
    finally:
        engine.dispose()
