import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from test_agent_audio_api import auth, client
from test_obs_status import FakeObs


DIRECT = 'D' * 43
BROKER = 'B' * 43


def test_direct_scope_and_unknown_observation(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_OBS_DIRECT_STATUS_TOKEN', DIRECT)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_STATUS_TOKEN', BROKER)
    api = client()
    with FakeObs() as obs:
        body = {'port': obs.port, 'password': 'test-password'}
        assert api.post('/api/v1/obs/direct-status', json=body).status_code == 401
        assert api.post('/api/v1/obs/direct-status', json=body, headers=auth(BROKER)).status_code == 403
        response = api.post('/api/v1/obs/direct-status', json=body, headers=auth(DIRECT))
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'private, no-store'
        assert response.json()['source'] == 'local_obs_direct'
        assert response.json()['obs']['current_scene'] == 'Studio'
        assert response.json()['obs']['scenes'] == ['Studio', 'Zprávy']
        assert response.json()['obs']['port'] == obs.port
        assert response.json()['obs']['obs_version'] == '33.0.1'
        assert 'test-password' not in response.text and 'never-return-me' not in response.text
        assert obs.requests == ['GetVersion', 'GetStreamStatus', 'GetSceneList', 'GetVideoSettings']
        bad = api.post('/api/v1/obs/direct-status', json={**body, 'password': 'incorrect'}, headers=auth(DIRECT)).json()
        assert bad == {'state': 'unknown', 'source': 'local_obs_direct', 'reason': 'authentication', 'obs': None}


def test_real_stdio_mcp_reads_fake_obs_directly(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    env = os.environ.copy()
    env.update(NEWSRS_DATA_DIR=str(tmp_path), NEWSRS_AGENT_OBS_DIRECT_STATUS_TOKEN=DIRECT,
               NEWSRS_AGENT_OBS_STATUS_TOKEN=BROKER)
    process = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'newsrs.agent_audio_api:app',
                                '--host', '127.0.0.1', '--port', str(port), '--no-access-log'],
                               cwd=backend, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(100):
            if process.poll() is not None: raise AssertionError('Test service stopped')
            try:
                with urlopen(Request(f'http://127.0.0.1:{port}/api/v1/obs/status',
                                     headers={'Authorization': 'Bearer ' + BROKER}), timeout=1): pass
                break
            except URLError: time.sleep(.05)
        else: raise AssertionError('Test service did not start')
        params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], cwd=backend,
                    env={'PYTHONPATH': str(backend), 'NEWSRS_AGENT_AUDIO_PORT': str(port),
                         'NEWSRS_AGENT_OBS_DIRECT_STATUS_TOKEN': DIRECT, 'NEWSRS_MCP_ALLOWED_SCOPES': 'OBS_DIRECT_STATUS'})
        with FakeObs() as obs:
            async def exercise():
                async with Client(params) as mcp:
                    assert {t.name for t in (await mcp.list_tools()).tools} == {'check_obs_direct'}
                    response = await mcp.call_tool('check_obs_direct', {'port': obs.port, 'password': 'test-password'})
                    assert not response.is_error and response.structured_content['source'] == 'local_obs_direct'
                    assert response.structured_content['obs']['current_scene'] == 'Studio'
                    assert response.structured_content['obs']['scenes'] == ['Studio', 'Zprávy']
                    assert 'test-password' not in str(response) and 'never-return-me' not in str(response)
                    bad = await mcp.call_tool('check_obs_direct', {'port': obs.port, 'password': 'incorrect'})
                    assert not bad.is_error and bad.structured_content['reason'] == 'authentication'
                    assert bad.structured_content['obs'] is None
                    assert (await mcp.call_tool('get_obs_status', {})).is_error
            asyncio.run(exercise())
    finally:
        process.terminate(); stdout, stderr = process.communicate(timeout=10)
    assert DIRECT not in stdout + stderr and 'test-password' not in stdout + stderr


def test_mcp_rejects_other_port_and_marks_stale(monkeypatch):
    from datetime import datetime, timedelta, timezone
    import json
    from newsrs import mcp_audio_server
    import httpx
    import pytest

    obs = {'checked_at': datetime.now(timezone.utc).isoformat(), 'active': True, 'reconnecting': False,
           'duration_ms': 0, 'output_bytes': 0, 'skipped_frames': 0, 'total_frames': 0,
           'current_scene': None, 'width': 1920, 'height': 1080, 'fps_numerator': 30, 'fps_denominator': 1,
           'port': 4456, 'obs_version': '33', 'websocket_version': '5', 'scenes': [],
           'scenes_truncated': False, 'render_stats': None}
    payload = {'state': 'observed', 'source': 'local_obs_direct', 'reason': None, 'obs': obs}
    def request(scope, path, headers, read, **kwargs):
        assert scope == 'OBS_DIRECT_STATUS' and kwargs['payload']['password'] == 'secret'
        response = httpx.Response(200, stream=httpx.ByteStream(json.dumps(payload).encode()))
        return read(response)
    monkeypatch.setattr(mcp_audio_server, '_request', request)
    with pytest.raises(mcp_audio_server.ToolError, match='portu'):
        mcp_audio_server.check_obs_direct(4455, 'secret')
    obs['port'] = 4455
    obs['checked_at'] = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    result = mcp_audio_server.check_obs_direct(4455, 'secret')
    assert result.state == 'unknown' and result.reason == 'stale' and result.source == 'local_obs_direct'
