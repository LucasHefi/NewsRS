import json
import os
from pathlib import Path
import selectors
import signal
import socket
import subprocess
import sys
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from test_obs_status import FakeObs
from newsrs.main import app
from newsrs.obs_status import ObsProblem, _validated_broker_snapshot


@pytest.fixture
def broker():
    processes = []

    def start(port, password='test-password'):
        process = subprocess.Popen([sys.executable, '-m', 'newsrs.obs_local_broker', '--port', str(port)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        processes.append(process)
        process.stdin.write((password + '\n').encode())
        process.stdin.close()
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            assert selector.select(10), 'broker did not start'
            line = process.stdout.readline()
        assert line, process.stderr.read().decode(errors='replace')
        return process, Path(json.loads(line)['socket'])

    yield start
    for process in processes:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
        process.wait(timeout=10)


def ask(path, request):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(15)
        client.connect(str(path))
        client.sendall(request + b'\n')
        with client.makefile('rb') as source:
            return json.loads(source.readline())


def test_broker_returns_only_read_only_snapshot_and_cleans_up(broker):
    with FakeObs() as obs:
        process, path = broker(obs.port)
        assert path.parent.stat().st_mode & 0o777 == 0o700
        assert path.stat().st_mode & 0o777 == 0o600
        for invalid in (b'{"operation":"StartStream"}', b'{"operation":"snapshot","port":4455}',
                        b'{"operation":"snapshot","password":"leak"}', b'[]', b'x' * 2048):
            assert ask(path, invalid) == {'ok': False, 'error': 'invalid_request'}
        assert obs.requests == []
        result = ask(path, b'{"operation":"snapshot"}')
        assert result['ok'] and result['snapshot']['current_scene'] == 'Studio'
        assert result['snapshot']['active'] is True
        assert 'never-return-me' not in json.dumps(result) and 'test-password' not in json.dumps(result)
        assert obs.requests == ['GetVersion', 'GetStreamStatus', 'GetSceneList', 'GetVideoSettings']
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=5) == 0
        assert not path.exists() and not path.parent.exists()
        assert b'test-password' not in process.stderr.read()


def test_broker_sanitizes_auth_failure(broker):
    with FakeObs() as obs:
        _process, path = broker(obs.port, 'wrong-secret')
        result = ask(path, b'{"operation":"snapshot"}')
        assert result == {'ok': False, 'error': 'authentication'}
        assert obs.requests == []


def test_broker_stops_with_an_incomplete_client_request(broker):
    process, path = broker(4455)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(str(path))
        client.sendall(b'{"operation":')
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=5) == 0
    assert not path.exists() and not path.parent.exists()


def test_broker_rejects_invalid_configuration_without_exposing_password():
    process = subprocess.run([sys.executable, '-m', 'newsrs.obs_local_broker', '--port', '0'],
                             input=b'confidential-test-password\n', capture_output=True, timeout=5)
    assert process.returncode == 2 and process.stdout == b''
    assert b'confidential-test-password' not in process.stderr


def test_app_can_read_configured_broker_without_receiving_credentials(broker, monkeypatch):
    with FakeObs() as obs:
        _process, path = broker(obs.port)
        monkeypatch.setenv('NEWSRS_OBS_BROKER_SOCKET', str(path))
        client = TestClient(app)
        assert client.post('/api/v1/obs/broker/check', json={'port': 4455}).status_code == 422
        assert client.post('/api/v1/obs/broker/check', json={}, headers={'Origin': 'https://untrusted.example'}).status_code == 403
        assert obs.requests == []
        response = client.post('/api/v1/obs/broker/check', json={})
        assert response.status_code == 200
        assert response.json()['current_scene'] == 'Studio'
        assert response.headers['cache-control'] == 'no-store'
        assert 'test-password' not in response.text and 'never-return-me' not in response.text
        assert obs.requests == ['GetVersion', 'GetStreamStatus', 'GetSceneList', 'GetVideoSettings']


def test_background_history_through_real_broker_with_simulated_obs(broker, tmp_path, monkeypatch):
    from newsrs import obs_alert_history
    from newsrs.migrate import upgrade_database
    monkeypatch.setenv('NEWSRS_DATA_DIR',str(tmp_path)); upgrade_database(tmp_path/'newsrs.sqlite3')
    with FakeObs() as obs:
        process, path = broker(obs.port)
        monkeypatch.setenv('NEWSRS_OBS_BROKER_SOCKET',str(path))
        api=TestClient(app); url='/api/v1/obs-alert-history'
        assert api.put(url+'/settings',json={'enabled':True,'expected_revision':0}).status_code==200
        observer=obs_alert_history.Observer(); assert observer.observe()
        page=api.get(url).json();assert page['state']=='active' and page['last_success_at']
        assert 'Studio' not in str(page) and 'test-password' not in str(page)
        process.send_signal(signal.SIGTERM); process.wait(timeout=5)
        assert observer.observe() and api.get(url).json()['state']=='unavailable'


def test_app_rejects_unconfigured_broker_and_malformed_response(tmp_path, monkeypatch):
    monkeypatch.delenv('NEWSRS_OBS_BROKER_SOCKET', raising=False)
    client = TestClient(app)
    response = client.post('/api/v1/obs/broker/check', json={})
    assert response.status_code == 502 and response.headers['x-newsrs-obs-error'] == 'broker_unavailable'
    path = tmp_path / 'fake.sock'
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path)); server.listen()
        def send_invalid():
            connection, _ = server.accept()
            with connection:
                connection.recv(2048)
                connection.sendall(b'{"ok":true,"snapshot":{"secret":"do-not-return"}}\n')
        thread = Thread(target=send_invalid, daemon=True); thread.start()
        monkeypatch.setenv('NEWSRS_OBS_BROKER_SOCKET', str(path))
        response = client.post('/api/v1/obs/broker/check', json={})
        thread.join(3)
        assert not thread.is_alive()
    assert response.status_code == 502 and response.headers['x-newsrs-obs-error'] == 'invalid_response'
    assert 'do-not-return' not in response.text and str(path) not in response.text


def test_broker_snapshot_drops_extra_data_and_rejects_invalid_fields():
    value = {'port': 4455, 'obs_version': '33', 'websocket_version': '5', 'active': True,
             'reconnecting': False, 'duration_ms': 42, 'output_bytes': 10, 'skipped_frames': 0,
             'total_frames': 30, 'current_scene': 'Studio', 'scenes': ['Studio'], 'scenes_truncated': False,
             'width': 1920, 'height': 1080, 'fps_numerator': 30, 'fps_denominator': 1,
             'checked_at': '2026-11-02T12:00:00Z', 'stream_key': 'not-allowed'}
    assert 'stream_key' not in _validated_broker_snapshot(value)
    stats = {'active_fps':29.97, 'average_render_ms':4.5, 'render_skipped_frames':2,
             'render_total_frames':1500, 'output_skipped_frames':1, 'output_total_frames':1499}
    assert _validated_broker_snapshot({**value, 'render_stats':{**stats,'secret':'not-allowed'}})['render_stats'] == stats
    assert _validated_broker_snapshot({**value, 'render_stats':{**stats,'active_fps':float('inf')}})['render_stats'] is None
    assert _validated_broker_snapshot(value)['render_stats'] is None
    for invalid in ({**value, 'active': 'true'}, {**value, 'port': 0}, {**value, 'checked_at': '2026-11-02'},
                    {**value, 'scenes': ['x'] * 201}, {**value, 'scenes_truncated': 1}):
        with pytest.raises(ObsProblem):
            _validated_broker_snapshot(invalid)


@pytest.mark.skipif(os.environ.get('NEWSRS_TEST_FLATPAK') != '1', reason='explicit Flatpak integration test')
def test_flatpak_snapshot_with_no_network_or_user_obs(broker):
    client = r'''
import json, os, socket, sys
path, port = sys.argv[1], int(sys.argv[2])
try:
    with socket.create_connection(('127.0.0.1',port),timeout=.5): direct = True
except OSError:
    direct = False
try:
    with open(os.path.join(os.path.dirname(path),'write-probe'), 'x') as marker:
        marker.write('synthetic')
    writable = True
except OSError:
    writable = False
with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
    s.settimeout(10);s.connect(path);s.sendall(b'{"operation":"StartStream"}\n');invalid=json.loads(s.makefile('rb').readline())
with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
    s.settimeout(10);s.connect(path);s.sendall(b'{"operation":"snapshot"}\n');result=json.loads(s.makefile('rb').readline())
print(json.dumps({'direct_tcp':direct,'directory_writable':writable,'invalid':invalid,'result':result}))
'''
    with FakeObs() as obs:
        _process, path = broker(obs.port)
        command = ['flatpak', 'run', '--sandbox', '--no-session-bus', '--unshare=network',
                   '--nosocket=x11', '--nosocket=wayland', '--nosocket=pulseaudio', '--nodevice=all',
                   f'--filesystem={path.parent}:ro', '--command=python3', 'com.obsproject.Studio',
                   '-I', '-S', '-c', client, str(path), str(obs.port)]
        result = subprocess.run(command, text=True, capture_output=True, timeout=30, check=True)
        answer = json.loads(result.stdout)
        assert answer['direct_tcp'] is False
        assert answer['directory_writable'] is False
        assert answer['invalid'] == {'ok': False, 'error': 'invalid_request'}
        assert answer['result']['ok'] and answer['result']['snapshot']['current_scene'] == 'Studio'
        assert 'test-password' not in result.stdout and 'never-return-me' not in result.stdout
        assert obs.requests == ['GetVersion', 'GetStreamStatus', 'GetSceneList', 'GetVideoSettings']
