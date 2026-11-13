import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from uuid import uuid4
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from newsrs import agent_visual_bridge_status as visual
from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_agent_audio_api import auth, client
from test_visual_media import upload

TOKEN = 'v' * 43
OTHER = 'h' * 43
START = 's' * 43
STOP = 't' * 43


def test_visual_context_validation_and_scopes(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path)); upgrade_database(tmp_path / 'newsrs.sqlite3')
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_BRIDGE_STATUS_TOKEN', TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_BRIDGE_START_TOKEN', START)
    monkeypatch.setenv('NEWSRS_AGENT_VISUAL_BRIDGE_STOP_TOKEN', STOP)
    monkeypatch.setenv('NEWSRS_AGENT_HLS_STATUS_TOKEN', OTHER)
    ordinary = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    original = httpx.Client
    def handler(request):
        response = ordinary.get(request.url.path)
        return httpx.Response(response.status_code, headers={'content-type':'application/json'}, stream=httpx.ByteStream(response.content))
    monkeypatch.setattr('newsrs.agent_hls_status.httpx.Client', lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    agent = client()
    try:
        path = '/api/v1/visual-bridge/status'
        assert agent.get(path, headers=auth(OTHER)).status_code == 403
        result = agent.get(path, headers=auth(TOKEN))
        assert result.status_code == 200 and result.headers['cache-control'] == 'private, no-store'
        assert result.json()['status'] == 'stopped' and result.json()['scene_id'] is None
        assert 'dataset_tag' not in result.json()
        stop = {'request_id':str(uuid4()),'action':'stop','epoch':result.json()['epoch']}
        assert agent.post('/api/v1/visual-control/requests', headers=auth(TOKEN), json=stop).status_code == 403
        assert agent.post('/api/v1/visual-control/requests', headers=auth(START), json=stop).status_code == 403
        assert agent.get(path, headers=auth(START)).status_code == 403
        monkeypatch.setattr(visual, '_dataset_tag', lambda:'0'*64)
        assert agent.get(path, headers=auth(TOKEN)).status_code == 409
        base = dict(status='stopped', port=None, scene_id=None, allow_current=None, epoch='a'*32, observed_at=time.time())
        with pytest.raises(ValueError): visual.Context(**{**base, 'port':1234})
        with pytest.raises(ValueError): visual.Context(**{**base, 'status':'running'})
        with pytest.raises(ValueError): visual.Context(**{**base, 'status':'running', 'port':1234, 'scene_id':'bad', 'allow_current':True})
        monkeypatch.setattr(visual, '_read', lambda *_: visual.InternalContext(**{**base, 'observed_at':time.time()-30, 'dataset_tag':'0'*64}))
        assert agent.get(path, headers=auth(TOKEN)).status_code == 409
    finally:
        agent.close(); ordinary.close()


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux visual supervisor')
def test_real_stdio_mcp_observes_visual_bridge_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path)); upgrade_database(tmp_path / 'newsrs.sqlite3')
    with TestClient(app) as ordinary:
        asset = upload(ordinary).json()
        scene = ordinary.post('/api/v1/visual/scenes', json={'name':'Test', 'items':[{'asset_id':asset['id']}]}).json()
    dist = tmp_path / 'dist'; dist.mkdir()
    for name in ('visual-output.html', 'visual.js', 'visual.css'):
        (dist / name).write_text('synthetic')
        (dist / name).chmod(0o644)
    def port():
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0)); return sock.getsockname()[1]
    ui_port, agent_port = port(), port()
    while agent_port == ui_port: agent_port = port()
    backend = Path(__file__).resolve().parents[1]
    env = os.environ.copy(); env.update(PYTHONPATH=str(backend), NEWSRS_AGENT_LOCAL_UI_PORT=str(ui_port),
                                         NEWSRS_AGENT_VISUAL_BRIDGE_STATUS_TOKEN=TOKEN,
                                         NEWSRS_AGENT_VISUAL_BRIDGE_START_TOKEN=START, NEWSRS_AGENT_VISUAL_BRIDGE_STOP_TOKEN=STOP)
    bootstrap = "import pathlib,newsrs.obs_visual_runtime as v; v.visual_assets_dir=lambda:pathlib.Path(" + repr(str(dist)) + "); import uvicorn; "
    if os.environ.get('NEWSRS_VISUAL_BROWSER_CONFIRM') == '1':
        web = backend.parent / 'frontend/dist'
        bootstrap += "from newsrs.main import app; from newsrs.local_ui import mount_web; app.state.desktop_origin=" + repr(f'http://127.0.0.1:{ui_port}') + "; mount_web(app,pathlib.Path(" + repr(str(web)) + ")); "
    bootstrap += "uvicorn.run('newsrs.main:app',host='127.0.0.1',port=" + str(ui_port) + ",proxy_headers=False)"
    commands = [[sys.executable, '-c', bootstrap], [sys.executable, '-m', 'uvicorn', 'newsrs.agent_audio_api:app', '--host', '127.0.0.1', '--port', str(agent_port), '--no-proxy-headers']]
    processes = [subprocess.Popen(cmd, cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for cmd in commands]
    try:
        for p, path, headers in [(ui_port, '/api/v1/health', {}), (agent_port, '/api/v1/visual-bridge/status', auth(TOKEN))]:
            for _ in range(150):
                if any(proc.poll() is not None for proc in processes): raise AssertionError('Test service stopped')
                try:
                    with urlopen(Request(f'http://127.0.0.1:{p}{path}', headers=headers), timeout=1): pass
                    break
                except URLError: time.sleep(.05)
            else: raise AssertionError('Test service unavailable')
        params = StdioServerParameters(command=sys.executable, args=['-m','newsrs.mcp_audio_server'], cwd=backend,
            env={'PYTHONPATH':str(backend), 'NEWSRS_AGENT_AUDIO_PORT':str(agent_port),
                 'NEWSRS_AGENT_VISUAL_BRIDGE_STATUS_TOKEN':TOKEN, 'NEWSRS_AGENT_VISUAL_BRIDGE_START_TOKEN':START,
                 'NEWSRS_AGENT_VISUAL_BRIDGE_STOP_TOKEN':STOP, 'NEWSRS_MCP_ALLOWED_SCOPES':'VISUAL_BRIDGE_STATUS,VISUAL_BRIDGE_START,VISUAL_BRIDGE_STOP'})
        async def scenario():
            async with Client(params) as mcp:
                assert {item.name for item in (await mcp.list_tools()).tools} == {'get_visual_bridge_status', 'get_visual_control_policy', 'get_visual_control_request', 'request_visual_bridge_start', 'execute_visual_bridge_start', 'request_visual_bridge_stop', 'execute_visual_bridge_stop'}
                stopped = await mcp.call_tool('get_visual_bridge_status', {})
                assert not stopped.is_error and stopped.structured_content['status'] == 'stopped'
                start_id = str(uuid4())
                proposal = {'request_id':start_id,'action':'start','epoch':stopped.structured_content['epoch'],
                            'scene_id':scene['id'],'expected_scene_revision':scene['revision'],
                            'allow_local_clients':True,'allow_current':True}
                pending = await mcp.call_tool('request_visual_bridge_start', {'request':proposal})
                assert not pending.is_error and pending.structured_content['status'] == 'pending'
                assert (await mcp.call_tool('get_visual_control_request',{'request_id':start_id})).structured_content==pending.structured_content
                assert (await mcp.call_tool('request_visual_bridge_start', {'request':proposal})).structured_content == pending.structured_content
                assert (await mcp.call_tool('execute_visual_bridge_start', {'request_id':start_id})).is_error
                if os.environ.get('NEWSRS_VISUAL_BROWSER_CONFIRM') == '1':
                    browser_env = os.environ.copy()
                    subprocess.run(['node',str(backend.parent/'tools/probes/visual_control_real_confirm.cjs'), '--isolated-test-server',
                                    f'http://127.0.0.1:{ui_port}', start_id, os.environ['NEWSRS_TEST_CHROMIUM']], env=browser_env, check=True, timeout=60)
                else:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-visual-control/requests/{start_id}/accept', data=b''), timeout=30): pass
                applied = await mcp.call_tool('execute_visual_bridge_start', {'request_id':start_id})
                assert not applied.is_error and applied.structured_content['status'] == 'completed' and applied.structured_content['result'] == 'applied', applied
                assert (await mcp.call_tool('get_visual_control_request',{'request_id':start_id})).structured_content==applied.structured_content
                try:
                    running = await mcp.call_tool('get_visual_bridge_status', {})
                    assert not running.is_error and running.structured_content['status'] == 'running'
                    assert running.structured_content['scene_id'] == scene['id'] and running.structured_content['allow_current'] is True
                    assert running.structured_content['epoch'] != stopped.structured_content['epoch']
                    stop_id = str(uuid4())
                    stop = {'request_id':stop_id,'action':'stop','epoch':running.structured_content['epoch']}
                    assert (await mcp.call_tool('request_visual_bridge_stop', {'request':stop})).structured_content['status'] == 'pending'
                    if os.environ.get('NEWSRS_VISUAL_BROWSER_CONFIRM') == '1':
                        subprocess.run(['node',str(backend.parent/'tools/probes/visual_control_real_confirm.cjs'), '--isolated-test-server',
                                        f'http://127.0.0.1:{ui_port}', stop_id, os.environ['NEWSRS_TEST_CHROMIUM'], 'stop'], env=os.environ.copy(), check=True, timeout=60)
                    else:
                        with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-visual-control/requests/{stop_id}/accept', data=b''), timeout=30): pass
                    result = await mcp.call_tool('execute_visual_bridge_stop', {'request_id':stop_id})
                    assert not result.is_error and result.structured_content['status'] == 'completed'
                    assert (await mcp.call_tool('execute_visual_bridge_stop', {'request_id':stop_id})).structured_content == result.structured_content
                finally:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/obs/visual-bridge/stop', data=b''), timeout=30): pass
                again = await mcp.call_tool('get_visual_bridge_status', {})
                assert again.structured_content['status'] == 'stopped' and again.structured_content['epoch'] != running.structured_content['epoch']
                settings = json.dumps({'mode':'direct','expected_revision':0}).encode()
                with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/agent-visual-control/settings/start', data=settings,
                                     headers={'Content-Type':'application/json'}, method='PUT'), timeout=10): pass
                direct_id = str(uuid4())
                direct = {**proposal, 'request_id':direct_id, 'epoch':again.structured_content['epoch']}
                direct_receipt = await mcp.call_tool('request_visual_bridge_start', {'request':direct})
                assert not direct_receipt.is_error and direct_receipt.structured_content['status'] == 'approved'
                try:
                    direct_result = await mcp.call_tool('execute_visual_bridge_start', {'request_id':direct_id})
                    assert not direct_result.is_error and direct_result.structured_content['status'] == 'completed'
                finally:
                    with urlopen(Request(f'http://127.0.0.1:{ui_port}/api/v1/obs/visual-bridge/stop', data=b''), timeout=30): pass
        asyncio.run(scenario())
    finally:
        for proc in processes: proc.terminate()
        for proc in processes: proc.wait(timeout=10)
