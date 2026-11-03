from concurrent.futures import ThreadPoolExecutor
import json
import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from newsrs import mcp_audio_server as mcp
from newsrs.stream_profiles import Draft
from test_agent_audio_api import client, auth
from test_job_queue import fixture_queue

READ = 'r' * 43
WRITE = 'w' * 43
OTHER = 'z' * 43


def test_agent_profiles_scopes_versions_validation_and_revocation(tmp_path, monkeypatch):
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN', READ)
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', WRITE)
        api = client(); url = '/api/v1/stream-profiles'
        payload = {'name': 'Test', 'platform': 'youtube'}
        assert api.get(url).status_code == 401
        assert api.get(url, headers=auth(WRITE)).status_code == 403
        assert api.post(url, headers=auth(READ), json=payload).status_code == 403
        assert api.get(url, headers=auth(OTHER)).status_code == 401
        assert api.post(url, headers={**auth(WRITE), 'Origin': 'http://127.0.0.1:5173'}, json=payload).status_code == 403
        assert client('192.0.2.3').get(url, headers=auth(READ)).status_code == 403
        invalid = api.post(url, headers=auth(WRITE), json={**payload, 'stream_key': 'sensitive-value'})
        assert invalid.status_code == 422 and 'sensitive-value' not in invalid.text
        created = api.post(url, headers=auth(WRITE), json=payload)
        assert created.status_code == 201 and created.headers['cache-control'] == 'private, no-store'
        profile = created.json(); identifier = profile['id']
        assert profile['revision'] == 1 and READ not in created.text and WRITE not in created.text
        assert api.get(url, headers=auth(READ)).json()[0] == profile
        assert api.get(url + '/capabilities', headers=auth(READ)).json()['obs'] == 'not_connected'
        validation = api.get(f'{url}/{identifier}/validation', headers=auth(READ)).json()
        assert validation['revision'] == 1 and validation['profile_id'] == identifier
        assert validation['validation']['applied'] is False and validation['validation']['obs'] == 'not_connected'
        update = {**profile['draft'], 'video_kbps': 7000, 'expected_revision': 1}
        assert api.put(f'{url}/{identifier}', headers=auth(READ), json=update).status_code == 403
        partial = {'name': 'Test', 'platform': 'youtube', 'video_kbps': 7000, 'expected_revision': 1}
        assert api.put(f'{url}/{identifier}', headers=auth(WRITE), json=partial).status_code == 422
        assert api.get(f'{url}/{identifier}', headers=auth(READ)).json() == profile
        assert api.put(f'{url}/{identifier}', headers=auth(WRITE), json=update).json()['revision'] == 2
        assert api.put(f'{url}/{identifier}', headers=auth(WRITE), json=update).status_code == 409
        assert api.get(f'{url}/{identifier}', headers=auth(READ)).json()['draft']['video_kbps'] == 7000
        assert len(ordinary.get(f'{url}/{identifier}/history').json()) == 2
        assert api.get(url + '/..%2fpasswd', headers=auth(READ)).status_code in (404, 422)
        assert api.post(f'{url}/{identifier}/apply', headers=auth(WRITE), json={}).status_code in (404, 405)
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', OTHER)
        assert api.put(f'{url}/{identifier}', headers=auth(WRITE), json=update).status_code == 401
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', READ)
        assert api.get(url, headers=auth(READ)).status_code == 503
    finally:
        engine.dispose()


def test_simultaneous_agent_profile_edits_reject_stale_version(tmp_path, monkeypatch):
    _, engine, _, _, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', WRITE)
        original = ordinary.post('/api/v1/stream-profiles', json={'name': 'Test', 'platform': 'kick'}).json()
        api = client(); url = '/api/v1/stream-profiles/' + original['id']
        def update(bitrate):
            return api.put(url, headers=auth(WRITE), json={**original['draft'], 'video_kbps': bitrate, 'expected_revision': 1}).status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(update, (4000, 5000))) == [200, 409]
        assert len(ordinary.get(url + '/history').json()) == 2
    finally:
        engine.dispose()


def test_mcp_profile_write_never_retries_or_leaks_token(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', WRITE)
    real_client = httpx.Client; seen = []
    def handler(request):
        seen.append(request)
        raise httpx.ReadTimeout('secret ' + WRITE, request=request)
    monkeypatch.setattr(mcp.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError) as error:
        mcp.create_stream_profile(Draft(name='Test', platform='custom'))
    assert len(seen) == 1 and seen[0].method == 'POST' and seen[0].url.host == '127.0.0.1'
    assert WRITE not in str(error.value) and 'ověřte aktuální stav' in str(error.value)


def test_mcp_rejects_wrong_profile_or_malformed_write_response(monkeypatch):
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_STREAM_SETTINGS_WRITE_TOKEN', WRITE)
    real_client = httpx.Client
    asked = '00000000-0000-0000-0000-000000000001'
    wrong = '00000000-0000-0000-0000-000000000002'
    profile = {'id': wrong, 'revision': 1, 'created_at': '2026-11-03T00:00:00Z',
               'updated_at': '2026-11-03T00:00:00Z', 'draft': Draft(name='Test', platform='custom').model_dump()}
    def handler(request):
        body = json.dumps([profile] if len(request.url.params) else profile).encode()
        return httpx.Response(200, stream=httpx.ByteStream(body))
    monkeypatch.setattr(mcp.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with pytest.raises(ToolError, match='neodpovídá'):
        mcp.get_stream_profile(asked)
    profile['id'] = 'not-a-uuid'
    with pytest.raises(ToolError):
        mcp.list_stream_profiles()
    def bad_write(_request):
        return httpx.Response(201, stream=httpx.ByteStream(json.dumps({**profile, 'secret': WRITE}).encode()))
    monkeypatch.setattr(mcp.httpx, 'Client', lambda **kwargs: real_client(transport=httpx.MockTransport(bad_write), **kwargs))
    with pytest.raises(ToolError) as error:
        mcp.create_stream_profile(Draft(name='Test', platform='custom'))
    assert WRITE not in str(error.value) and 'ověřte aktuální stav' in str(error.value)
