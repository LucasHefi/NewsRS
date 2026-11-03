from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from newsrs import agent_obs_video
from newsrs.agent_audio_api import app as agent_app
from test_agent_audio_api import auth, client
from test_job_queue import fixture_queue
from test_obs_video_apply import FakeVideoObs

READ = 'r' * 43
PREVIEW = 'p' * 43
WRITE = 'w' * 43
OTHER = 'z' * 43


@pytest.fixture(autouse=True)
def clear_previews():
    with agent_obs_video._guard: agent_obs_video._pending.clear()
    yield
    with agent_obs_video._guard: agent_obs_video._pending.clear()


def prepare(tmp_path, monkeypatch, obs):
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN', PREVIEW)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN', WRITE)
    monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PORT', str(obs.port))
    monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PASSWORD', 'test-password')
    profile = ordinary.post('/api/v1/stream-profiles', json={'name': 'Test', 'platform': 'custom',
        'width': 1920, 'height': 1080, 'fps_numerator': 30000, 'fps_denominator': 1001}).json()
    return engine, ordinary, profile, client()


def preview(api, profile, token=PREVIEW):
    return api.post(f"/api/v1/stream-profiles/{profile['id']}/obs-video/preview",
                    headers=auth(token), json={'expected_revision': profile['revision']})


def apply(api, ticket, confirmed=True, token=WRITE):
    return api.post('/api/v1/stream-profiles/obs-video/apply', headers=auth(token),
                    json={'ticket': ticket, 'confirmed': confirmed})


def test_scoped_preview_single_use_confirmation_and_readback(tmp_path, monkeypatch):
    with FakeVideoObs() as obs:
        engine, _, profile, api = prepare(tmp_path, monkeypatch, obs)
        try:
            assert preview(api, profile, READ).status_code == 403
            assert preview(api, profile, WRITE).status_code == 403
            result = preview(api, profile)
            assert result.status_code == 200 and result.headers['cache-control'] == 'private, no-store'
            value = result.json(); ticket = value['ticket']
            assert value['revision'] == 1 and value['valid_for_seconds'] == 60
            assert value['target']['width'] == 1920 and value['obs']['profile'] == 'Testovací profil'
            assert 'test-password' not in result.text and PREVIEW not in result.text
            assert apply(api, ticket, token=PREVIEW).status_code == 403
            assert apply(api, ticket, confirmed=False).status_code == 422
            assert apply(api, ticket, confirmed=1).status_code == 422
            assert 'SetVideoSettings' not in obs.requests
            changed = apply(api, ticket)
            assert changed.status_code == 200 and changed.json()['result']['outcome'] == 'applied'
            assert obs.video['outputWidth'] == 1920 and obs.video['baseWidth'] == 1920
            assert obs.requests.count('SetVideoSettings') == 1
            assert 'test-password' not in changed.text and ticket not in changed.text and WRITE not in changed.text
            assert apply(api, ticket).status_code == 409
        finally: engine.dispose()


def test_active_output_stale_draft_obs_conflict_and_expiry_never_write(tmp_path, monkeypatch):
    with FakeVideoObs() as obs:
        engine, ordinary, profile, api = prepare(tmp_path, monkeypatch, obs)
        try:
            obs.active = True
            state = preview(api, profile).json()
            assert state['ticket'] is None and state['valid_for_seconds'] == 0
            obs.active = False
            ticket = preview(api, profile).json()['ticket']
            updated = ordinary.put(f"/api/v1/stream-profiles/{profile['id']}", json={**profile['draft'], 'expected_revision': 1, 'video_kbps': 7000}).json()
            assert apply(api, ticket).status_code == 409
            assert preview(api, profile).status_code == 409
            ticket = preview(api, updated).json()['ticket']
            obs.video['baseWidth'] = 1280
            assert apply(api, ticket).json()['result']['outcome'] == 'conflict'
            assert apply(api, ticket).status_code == 409
            obs.video['baseWidth'] = 1920
            now = [1000.0]; monkeypatch.setattr(agent_obs_video, '_now', lambda: now[0])
            ticket = preview(api, updated).json()['ticket']
            now[0] += 60
            assert apply(api, ticket).status_code == 409
            assert 'SetVideoSettings' not in obs.requests
        finally: engine.dispose()


def test_output_starting_after_preview_never_triggers_change(tmp_path, monkeypatch):
    with FakeVideoObs() as obs:
        engine, _, profile, api = prepare(tmp_path, monkeypatch, obs)
        try:
            ticket = preview(api, profile).json()['ticket']
            obs.record = True
            assert apply(api, ticket).json()['result']['outcome'] == 'output_active'
            assert apply(api, ticket).status_code == 409
            assert 'SetVideoSettings' not in obs.requests
        finally: engine.dispose()


def test_profile_changed_during_preview_does_not_issue_ticket(tmp_path, monkeypatch):
    with FakeVideoObs() as obs:
        engine, ordinary, profile, api = prepare(tmp_path, monkeypatch, obs)
        actual_run = agent_obs_video.obs_video_apply._run
        async def concurrent_edit(*args, **kwargs):
            state = await actual_run(*args, **kwargs)
            assert ordinary.put(f"/api/v1/stream-profiles/{profile['id']}",
                json={**profile['draft'], 'video_kbps': 7000, 'expected_revision': 1}).status_code == 200
            return state
        monkeypatch.setattr(agent_obs_video.obs_video_apply, '_run', concurrent_edit)
        try:
            assert preview(api, profile).status_code == 409
            assert not agent_obs_video._pending and 'SetVideoSettings' not in obs.requests
        finally: engine.dispose()


def test_credentials_change_and_uncertain_result_are_one_attempt(tmp_path, monkeypatch):
    with FakeVideoObs(disconnect=True) as obs:
        engine, _, profile, api = prepare(tmp_path, monkeypatch, obs)
        try:
            ticket = preview(api, profile).json()['ticket']
            monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PASSWORD', 'different')
            assert apply(api, ticket).status_code == 409
            assert 'SetVideoSettings' not in obs.requests
            monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PASSWORD', 'test-password')
            ticket = preview(api, profile).json()['ticket']
            assert apply(api, ticket).json()['result']['outcome'] == 'uncertain'
            assert apply(api, ticket).status_code == 409
            assert obs.requests.count('SetVideoSettings') == 1
        finally: engine.dispose()


def test_revoking_preview_scope_invalidates_outstanding_ticket(tmp_path, monkeypatch):
    with FakeVideoObs() as obs:
        engine, _, profile, api = prepare(tmp_path, monkeypatch, obs)
        try:
            ticket = preview(api, profile).json()['ticket']
            monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN', OTHER)
            assert apply(api, ticket).status_code == 409
            assert apply(api, ticket).status_code == 409
            assert preview(api, profile, PREVIEW).status_code == 401
            assert 'SetVideoSettings' not in obs.requests
        finally: engine.dispose()


def test_revocation_during_preview_does_not_issue_ticket(tmp_path, monkeypatch):
    with FakeVideoObs() as obs:
        engine, _, profile, api = prepare(tmp_path, monkeypatch, obs)
        actual_run = agent_obs_video.obs_video_apply._run
        async def rotate_grant(*args, **kwargs):
            state = await actual_run(*args, **kwargs)
            monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN', OTHER)
            return state
        monkeypatch.setattr(agent_obs_video.obs_video_apply, '_run', rotate_grant)
        try:
            assert preview(api, profile).status_code == 409
            assert not agent_obs_video._pending and 'SetVideoSettings' not in obs.requests
        finally: engine.dispose()


def test_concurrent_application_uses_ticket_only_once(tmp_path, monkeypatch):
    with FakeVideoObs() as obs:
        engine, _, profile, api = prepare(tmp_path, monkeypatch, obs)
        try:
            ticket = preview(api, profile).json()['ticket']
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(lambda _: apply(api, ticket), range(2)))
            assert sorted(item.status_code for item in responses) == [200, 409]
            assert obs.requests.count('SetVideoSettings') == 1
        finally: engine.dispose()


def test_private_unix_peer_supported_but_no_origin_or_forwarding(tmp_path, monkeypatch):
    with FakeVideoObs() as obs:
        engine, _, profile, _ = prepare(tmp_path, monkeypatch, obs)
        try:
            monkeypatch.setattr(agent_app.state, 'unix_listener', True)
            unix = TestClient(agent_app, client=None, base_url='http://127.0.0.1')
            url = f"/api/v1/stream-profiles/{profile['id']}/obs-video/preview"
            body = {'expected_revision': 1}
            assert unix.post(url, headers={**auth(PREVIEW), 'Origin': 'http://localhost'}, json=body).status_code == 403
            assert unix.post(url, headers={**auth(PREVIEW), 'X-Forwarded-For': '127.0.0.1'}, json=body).status_code == 403
            assert unix.post(url, headers=auth(PREVIEW), json=body).status_code == 200
        finally: engine.dispose()


def test_mcp_uncertain_apply_is_not_retried_or_leaked(monkeypatch):
    import httpx
    from mcp.server.mcpserver.exceptions import ToolError
    from newsrs import mcp_audio_server as mcp

    monkeypatch.setenv('NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN', WRITE)
    real_client = httpx.Client; seen = []
    def fail(request):
        seen.append(request)
        raise httpx.ReadTimeout('secret ' + WRITE, request=request)
    monkeypatch.setattr(mcp.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(fail), **kwargs))
    ticket = 't' * 43
    with pytest.raises(ToolError) as error:
        mcp.apply_stream_profile(ticket, True)
    assert len(seen) == 1 and seen[0].method == 'POST'
    assert WRITE not in str(error.value) and ticket not in str(error.value)
    assert 'ověřte aktuální stav' in str(error.value)
    with pytest.raises(ToolError): mcp.apply_stream_profile(ticket, False)
    with pytest.raises(ToolError): mcp.apply_stream_profile(ticket, 1)
    assert len(seen) == 1


def test_real_mcp_client_previews_and_applies_to_simulated_obs(tmp_path, monkeypatch, capfd):
    import asyncio
    import os
    from pathlib import Path
    import socket
    import subprocess
    import sys
    import time
    from urllib.error import URLError
    from urllib.request import ProxyHandler, Request, build_opener
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    with FakeVideoObs() as obs:
        engine, _, profile, _ = prepare(tmp_path, monkeypatch, obs)
        tickets = []
        with socket.socket() as reservation:
            reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
        backend_dir = Path(__file__).resolve().parents[1]
        env = os.environ.copy(); env['NEWSRS_AGENT_AUDIO_PORT'] = str(port); env['PYTHONPATH'] = str(backend_dir)
        service = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--port', str(port)],
                                   cwd=backend_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            opener = build_opener(ProxyHandler({}))
            for _ in range(100):
                if service.poll() is not None: raise AssertionError('Agent service stopped')
                try:
                    with opener.open(Request(f'http://127.0.0.1:{port}/api/v1/stream-profiles', headers=auth(READ)), timeout=1): pass
                    break
                except URLError: time.sleep(0.05)
            else: raise AssertionError('Agent service did not start')

            async def exercise():
                options = {'PYTHONPATH': str(backend_dir), 'NEWSRS_AGENT_AUDIO_PORT': str(port),
                           'NEWSRS_AGENT_OBS_VIDEO_PREVIEW_TOKEN': PREVIEW, 'NEWSRS_AGENT_OBS_VIDEO_WRITE_TOKEN': WRITE}
                params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], env=options, cwd=backend_dir)
                async with Client(params) as mcp:
                    tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}
                    assert tools['apply_stream_profile'].annotations.destructive_hint is True
                    args = {'profile_id': profile['id'], 'expected_revision': 1}
                    first = await mcp.call_tool('preview_stream_profile_apply', args)
                    assert not first.is_error and first.structured_content['obs']['outcome'] == 'preview'
                    ticket = first.structured_content['ticket']
                    tickets.append(ticket)
                    assert 'test-password' not in str(first.content)
                    assert (await mcp.call_tool('apply_stream_profile', {'ticket': ticket, 'confirmed': False})).is_error
                    assert (await mcp.call_tool('apply_stream_profile', {'ticket': ticket, 'confirmed': 1})).is_error
                    assert 'SetVideoSettings' not in obs.requests
                    applied = await mcp.call_tool('apply_stream_profile', {'ticket': ticket, 'confirmed': True})
                    assert not applied.is_error and applied.structured_content['result']['outcome'] == 'applied'
                    assert (await mcp.call_tool('apply_stream_profile', {'ticket': ticket, 'confirmed': True})).is_error
                    assert obs.requests.count('SetVideoSettings') == 1
                    assert ticket not in str(applied.content)
            asyncio.run(exercise())
        finally:
            service.terminate(); stdout, stderr = service.communicate(timeout=10); engine.dispose()
        captured = capfd.readouterr()
        assert all(secret not in stdout + stderr + captured.out + captured.err for secret in (PREVIEW, WRITE, 'test-password', *tickets))


def test_real_unix_agent_socket_previews_and_applies(tmp_path, monkeypatch):
    import httpx
    import os
    from pathlib import Path
    import select
    import subprocess
    import sys

    with FakeVideoObs() as obs:
        engine, _, profile, _ = prepare(tmp_path, monkeypatch, obs)
        backend_dir = Path(__file__).resolve().parents[1]
        env = os.environ.copy(); env['PYTHONPATH'] = str(backend_dir)
        service = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'], cwd=backend_dir,
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        socket_path = None
        try:
            ready, _, _ = select.select([service.stdout], [], [], 15)
            assert ready and service.poll() is None
            socket_path = Path(service.stdout.readline().strip())
            assert socket_path.name == 'audio.sock' and socket_path.is_socket()
            transport = httpx.HTTPTransport(uds=str(socket_path))
            with httpx.Client(transport=transport, base_url='http://localhost', trust_env=False, timeout=10) as agent:
                url = f"/api/v1/stream-profiles/{profile['id']}/obs-video/preview"
                response = agent.post(url, headers=auth(PREVIEW), json={'expected_revision': 1})
                assert response.status_code == 200
                ticket = response.json()['ticket']
                result = agent.post('/api/v1/stream-profiles/obs-video/apply', headers=auth(WRITE),
                                    json={'ticket': ticket, 'confirmed': True})
                assert result.status_code == 200 and result.json()['result']['outcome'] == 'applied'
                assert obs.requests.count('SetVideoSettings') == 1
        finally:
            service.terminate(); stdout, stderr = service.communicate(timeout=10); engine.dispose()
        assert socket_path is not None and not socket_path.exists()
        assert all(secret not in stdout + stderr for secret in (PREVIEW, WRITE, 'test-password'))
