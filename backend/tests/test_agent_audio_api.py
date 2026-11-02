import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi.testclient import TestClient

from newsrs.agent_audio_api import app
from test_job_queue import fixture_queue
from test_playlist import make_track

PLAYLIST_TOKEN = 'a' * 43
AUDIO_TOKEN = 'b' * 43
OTHER_TOKEN = 'c' * 43


def client(peer='127.0.0.1'):
    return TestClient(app, base_url='http://127.0.0.1:18766', client=(peer, 1234))


def auth(token):
    return {'Authorization': 'Bearer ' + token}


def test_scoped_audio_full_range_and_revocation_of_approval(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, _, _, _, _ = fixture_queue(tmp_path, monkeypatch)
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    track = make_track(tmp_path, queue, spec, 'agent-test')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    added = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()
    entry = added['entries'][0]['id']
    api = client(); url = f'/api/v1/playlist/entries/{entry}/audio'
    assert api.get('/api/v1/playlist').status_code == 401
    assert api.get('/api/v1/playlist', headers=auth(AUDIO_TOKEN)).status_code == 403
    assert api.get(url, headers=auth(PLAYLIST_TOKEN)).status_code == 403
    assert api.get(url, headers=auth(OTHER_TOKEN)).status_code == 401
    result = api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN))
    assert result.status_code == 200 and result.json()['entries'][0]['id'] == entry
    assert api.get('/api/v1/playlist', headers={'Authorization': 'bearer ' + PLAYLIST_TOKEN}).status_code == 200
    assert result.headers['cache-control'] == 'private, no-store'
    complete = api.get(url, headers=auth(AUDIO_TOKEN))
    assert complete.status_code == 200 and complete.content == (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()
    partial = api.get(url, headers={**auth(AUDIO_TOKEN), 'Range': 'bytes=2-7'})
    assert partial.status_code == 206 and partial.content == complete.content[2:8]
    assert api.head(url, headers=auth(AUDIO_TOKEN)).status_code == 200
    assert api.get(url, headers={**auth(AUDIO_TOKEN), 'Range': 'bytes=99999-'}).status_code == 416
    assert api.get('/api/v1/playlist/entries/..%2f..%2fetc%2fpasswd/audio', headers=auth(AUDIO_TOKEN)).status_code in (404, 422)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', OTHER_TOKEN)
    assert api.get(url, headers=auth(AUDIO_TOKEN)).status_code == 401
    assert api.get(url, headers=auth(OTHER_TOKEN)).status_code == 200
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
    assert api.get(url, headers=auth(OTHER_TOKEN)).status_code == 409
    assert AUDIO_TOKEN not in complete.text
    engine.dispose()


def test_fail_closed_invalid_configuration_and_credential_is_not_echoed(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.delenv('NEWSRS_AGENT_PLAYLIST_TOKEN', raising=False)
    monkeypatch.delenv('NEWSRS_AGENT_AUDIO_TOKEN', raising=False)
    api = client()
    assert api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', 'short')
    assert api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', PLAYLIST_TOKEN)
    assert api.get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    for headers in ({}, {'Authorization': 'Bearer sensitive-not-valid'},
                    [('Authorization', 'Bearer ' + PLAYLIST_TOKEN), ('Authorization', 'Bearer ' + PLAYLIST_TOKEN)]):
        result = api.get('/api/v1/playlist', headers=headers)
        assert result.status_code == 401
        assert PLAYLIST_TOKEN not in result.text and 'sensitive-not-valid' not in result.text
    assert api.get('/api/v1/playlist?token=' + PLAYLIST_TOKEN).status_code == 401


def test_remote_forwarded_and_browser_requests_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('NEWSRS_AGENT_PLAYLIST_TOKEN', PLAYLIST_TOKEN)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', AUDIO_TOKEN)
    assert client('192.0.2.2').get('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 403
    for extra in ({'Origin': 'http://127.0.0.1:5173'}, {'X-Forwarded-For': '127.0.0.1'}, {'Forwarded': 'for=127.0.0.1'}):
        assert client().get('/api/v1/playlist', headers={**auth(PLAYLIST_TOKEN), **extra}).status_code == 403
    assert client().get('/api/v1/playlist', headers={**auth(PLAYLIST_TOKEN), 'Host': 'evil.example'}).status_code == 400
    assert client().get('/api/v1/health', headers=auth(PLAYLIST_TOKEN)).status_code == 404
    assert client().post('/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)).status_code == 405


def test_token_generator_outputs_distinct_well_formed_values():
    results = [subprocess.run([sys.executable, '-m', 'newsrs.agent_audio_api', '--generate-token'],
                              capture_output=True, text=True, timeout=10, check=True) for _ in range(2)]
    values = [result.stdout.strip() for result in results]
    assert all(re.fullmatch(r'[A-Za-z0-9_-]{43}', value) for value in values)
    assert values[0] != values[1]


def test_local_client_transfers_complete_file_over_real_http(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'agent-http')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()['entries'][0]['id']
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', 0)); port = reservation.getsockname()[1]
    env = os.environ.copy()
    env.update(NEWSRS_AGENT_PLAYLIST_TOKEN=PLAYLIST_TOKEN, NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN)
    server = subprocess.Popen([sys.executable, '-m', 'newsrs.agent_audio_api', '--port', str(port)],
                              cwd=Path(__file__).resolve().parents[1], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        base = f'http://127.0.0.1:{port}'
        for _ in range(100):
            if server.poll() is not None: raise AssertionError('Isolated test server stopped unexpectedly')
            try:
                with urlopen(Request(base + '/api/v1/playlist', headers=auth(PLAYLIST_TOKEN)), timeout=1) as response:
                    assert response.status == 200
                break
            except URLError:
                time.sleep(0.05)
        else:
            raise AssertionError('Isolated test server did not start')
        path = base + f'/api/v1/playlist/entries/{entry}/audio'
        with urlopen(Request(path, headers=auth(AUDIO_TOKEN)), timeout=5) as response:
            assert response.read() == (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()
        with urlopen(Request(path, headers={**auth(AUDIO_TOKEN), 'Range': 'bytes=1-4'}), timeout=5) as response:
            assert response.status == 206 and response.read() == (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()[1:5]
        try:
            urlopen(Request(path, headers=auth(PLAYLIST_TOKEN)), timeout=5)
            raise AssertionError('Wrong scope was accepted')
        except HTTPError as error:
            assert error.code == 403
    finally:
        server.terminate()
        stdout, stderr = server.communicate(timeout=10)
        engine.dispose()
    assert PLAYLIST_TOKEN not in stdout + stderr and AUDIO_TOKEN not in stdout + stderr
