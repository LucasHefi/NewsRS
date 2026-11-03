"""Lifecycle checks for the user-controlled local audio service."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest

from newsrs.main import app
from newsrs.obs_hls_runtime import HlsManager, manager
from test_job_queue import fixture_queue
from test_playlist import make_track
from test_sandbox_audio_bridge import bridge_request


@pytest.fixture
def configured(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'managed-hls')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    assert ordinary.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':0}).status_code == 201
    encoder = tmp_path / 'ffmpeg'
    encoder.write_text('#!/usr/bin/python3\nimport sys\n'
                       'if "-version" in sys.argv: sys.exit(0)\n'
                       'sys.stdin.buffer.read()\nsys.stdout.buffer.write(b"synthetic-ts")\n')
    encoder.chmod(0o700)
    monkeypatch.setenv('TMPDIR', str(tmp_path))
    client = TestClient(app, client=('127.0.0.1', 12345))
    try:
        yield client, encoder, tmp_path
    finally:
        manager.stop(); engine.dispose()


def port_closed(port, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=.2): pass
        except OSError:
            return True
        time.sleep(.05)
    return False


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_start_use_stop_and_validation(configured):
    client, encoder, _ = configured
    assert client.get('/api/v1/obs/hls-bridge').json() == {'status':'stopped','port':None}
    assert client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':False}).status_code == 422
    assert client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':'relative'}).status_code == 422
    assert client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':'/no/such/ffmpeg'}).status_code == 409
    started = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)})
    assert started.status_code == 200 and started.json()['status'] == 'running'
    port = started.json()['port']
    assert client.get('/api/v1/obs/hls-bridge').json() == started.json()
    assert client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)}).json() == started.json()
    status, manifest, _ = bridge_request(port, 'GET', '/hls/index.m3u8')
    assert status == 200
    segment = next(line for line in manifest.decode().splitlines() if line.startswith('/hls/'))
    assert bridge_request(port, 'GET', segment)[:2] == (200, b'synthetic-ts')
    assert client.post('/api/v1/obs/hls-bridge/stop').json() == {'status':'stopped','port':None}
    assert port_closed(port)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_only_local_requests_and_one_supervisor_per_data_folder(configured):
    client, encoder, _ = configured
    remote = TestClient(app, client=('192.0.2.1', 1))
    assert remote.get('/api/v1/obs/hls-bridge').status_code == 403
    assert remote.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)}).status_code == 403
    assert client.get('/api/v1/obs/hls-bridge', headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
    result = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)})
    assert result.status_code == 200
    competitor = HlsManager()
    try:
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as error:
            competitor.start(str(encoder))
        assert error.value.status_code == 409
    finally:
        competitor.stop()


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_unexpected_supervisor_death_stops_child_and_releases_lock(configured):
    client, encoder, _ = configured
    first = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)}).json()
    process = manager._process
    assert process is not None
    os.kill(process.pid, signal.SIGKILL)
    process.wait(timeout=5)
    assert port_closed(first['port'])
    assert client.get('/api/v1/obs/hls-bridge').json() == {'status':'stopped','port':None}
    second = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)})
    assert second.status_code == 200 and second.json()['status'] == 'running'


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_bridge_child_crash_stops_supervisor_and_does_not_inherit_agent_tokens(configured):
    client, encoder, _ = configured
    started = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)}).json()
    supervisor = manager._process
    assert supervisor is not None
    children = Path(f'/proc/{supervisor.pid}/task/{supervisor.pid}/children')
    for _ in range(100):
        pids = children.read_text().split()
        if pids: break
        time.sleep(.02)
    assert len(pids) == 1
    child_pid = int(pids[0])
    environment = Path(f'/proc/{child_pid}/environ').read_bytes()
    assert b'NEWSRS_AGENT_AUDIO_TOKEN=' not in environment and b'NEWSRS_AGENT_PLAYLIST_TOKEN=' not in environment
    os.kill(child_pid, signal.SIGKILL)
    assert port_closed(started['port'])
    for _ in range(100):
        if client.get('/api/v1/obs/hls-bridge').json()['status'] == 'stopped': break
        time.sleep(.05)
    assert client.get('/api/v1/obs/hls-bridge').json()['status'] == 'stopped'


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_parent_death_stops_supervisor_and_bridge(configured):
    _, encoder, root = configured
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
    env['NEWSRS_DATA_DIR'] = str(root)
    code = ('import json,time; from newsrs.obs_hls_runtime import HlsManager; '
            f'm=HlsManager(); print(json.dumps(m.start({str(encoder)!r})),flush=True); time.sleep(60)')
    parent = subprocess.Popen([sys.executable, '-c', code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        import select
        assert select.select([parent.stdout], [], [], 15)[0]
        status = json.loads(parent.stdout.readline())
        assert status['status'] == 'running'
        os.kill(parent.pid, signal.SIGKILL); parent.wait(timeout=5)
        assert port_closed(status['port'])
        next_manager = HlsManager()
        try:
            from fastapi import HTTPException
            for attempt in range(30):
                try:
                    restarted = next_manager.start(str(encoder)); break
                except HTTPException as error:
                    assert error.status_code == 409 and attempt < 29
                    time.sleep(.2)
            assert restarted['status'] == 'running'
        finally:
            next_manager.stop()
    finally:
        if parent.poll() is None:
            parent.kill(); parent.wait(timeout=5)
        parent.stdout.close(); parent.stderr.close()
