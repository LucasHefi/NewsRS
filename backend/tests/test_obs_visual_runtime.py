import json
import os
import signal
import socket
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.obs_visual_runtime import VisualManager, manager
from test_sandbox_audio_bridge import bridge_request
from test_visual_media import PNG, upload


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    dist = tmp_path / 'dist'; dist.mkdir()
    for name, content in [('visual-output.html', '<html>output</html>'), ('visual.js', 'console.log(1)'), ('visual.css', 'body{}')]:
        (dist / name).write_text(content)
        (dist / name).chmod(0o644)
    monkeypatch.setattr('newsrs.obs_visual_runtime.visual_assets_dir', lambda: dist)
    with TestClient(app, client=('127.0.0.1', 12345)) as client:
        asset = upload(client).json()
        scene = client.post('/api/v1/visual/scenes', json={'name': 'Scéna', 'items': [{'asset_id': asset['id']}]}).json()
        yield client, scene, asset, dist
    manager.close()


def port_closed(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=.3):
            return False
    except OSError:
        return True


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_visual_bridge_scoped_to_scene_and_stops(configured):
    client, scene, asset, _ = configured
    request = {'scene_id': scene['id'], 'allow_local_clients': True, 'allow_current': False}
    assert client.get('/api/v1/obs/visual-bridge').json() == {'status':'stopped','port':None,'scene_id':None,'allow_current':None}
    assert client.post('/api/v1/obs/visual-bridge/start', json={**request, 'allow_local_clients': False}).status_code == 422
    assert client.post('/api/v1/obs/visual-bridge/start', json={**request, 'scene_id':str(uuid4())}).status_code == 404
    assert client.post('/api/v1/obs/visual-bridge/start', json={**request, 'allow_current': 'yes'}).status_code == 422
    started = client.post('/api/v1/obs/visual-bridge/start', json=request)
    assert started.status_code == 200
    port = started.json()['port']
    assert started.json() == {'status':'running','port':port,'scene_id':scene['id'],'allow_current':False}
    assert client.post('/api/v1/obs/visual-bridge/start', json=request).json() == started.json()
    assert client.post('/api/v1/obs/visual-bridge/start', json={**request, 'allow_current':True}).status_code == 409
    assert bridge_request(port, 'GET', '/?newsrs_visual_scene='+scene['id'])[0] == 200
    assert json.loads(bridge_request(port, 'GET', '/api/v1/visual/scenes/'+scene['id'])[1])['id'] == scene['id']
    assert bridge_request(port, 'GET', '/api/v1/visual/assets/'+asset['id']+'/content')[:2] == (200, PNG)
    assert bridge_request(port, 'GET', '/api/v1/playback/lease/current')[0] == 404
    assert bridge_request(port, 'GET', '/api/v1/visual/scenes/'+str(uuid4()))[0] == 404
    other = VisualManager()
    try:
        with pytest.raises(HTTPException) as error:
            other.start(scene['id'], False)
        assert error.value.status_code == 409
    finally:
        other.close()
    assert client.post('/api/v1/obs/visual-bridge/stop').json() == {'status':'stopped','port':None,'scene_id':None,'allow_current':None}
    assert port_closed(port)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_visual_bridge_optional_current_and_app_shutdown(configured):
    client, scene, _, _ = configured
    started = client.post('/api/v1/obs/visual-bridge/start', json={'scene_id':scene['id'],'allow_local_clients':True,'allow_current':True})
    assert started.status_code == 200
    port = started.json()['port']
    status, data, _ = bridge_request(port, 'GET', '/api/v1/playback/lease/current')
    assert status == 200 and json.loads(data) == {'reported': None}
    assert bridge_request(port, 'GET', '/?newsrs_visual_scene='+scene['id']+'&now_playing=1')[0] == 200
    assert client.get('/api/v1/obs/visual-bridge', headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
    manager.close()
    assert port_closed(port)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_visual_bridge_missing_assets_does_not_leave_a_running_service(configured):
    client, scene, _, dist = configured
    (dist / 'visual.js').unlink()
    result = client.post('/api/v1/obs/visual-bridge/start', json={'scene_id':scene['id'],'allow_local_clients':True})
    assert result.status_code == 503
    assert client.get('/api/v1/obs/visual-bridge').json() == {'status':'stopped','port':None,'scene_id':None,'allow_current':None}


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_linked_package_assets_are_snapshotted_before_serving(configured):
    client, scene, _, dist = configured
    source = dist / 'visual.js'
    original = source.read_bytes()
    os.link(source, dist.parent / 'package-link.js')
    assert source.stat().st_nlink == 2
    started = client.post('/api/v1/obs/visual-bridge/start', json={'scene_id':scene['id'],'allow_local_clients':True})
    assert started.status_code == 200
    source.write_text('changed')
    assert bridge_request(started.json()['port'], 'GET', '/visual.js')[:2] == (200, original)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_visual_supervisor_death_stops_bridge_and_releases_lock(configured):
    client, scene, _, _ = configured
    request = {'scene_id':scene['id'],'allow_local_clients':True}
    first = client.post('/api/v1/obs/visual-bridge/start', json=request).json()
    supervisor = manager._process
    assert supervisor is not None
    children = Path(f'/proc/{supervisor.pid}/task/{supervisor.pid}/children')
    for _ in range(100):
        pids = children.read_text().split()
        if pids: break
        time.sleep(.02)
    assert len(pids) == 1
    environment = Path(f'/proc/{pids[0]}/environ').read_bytes()
    assert b'NEWSRS_AGENT_VISUAL_TOKEN=' not in environment
    assert b'NEWSRS_AGENT_VISUAL_SCENE_ID=' not in environment
    os.kill(supervisor.pid, signal.SIGKILL); supervisor.wait(timeout=5)
    for _ in range(100):
        if port_closed(first['port']): break
        time.sleep(.05)
    assert port_closed(first['port'])
    assert client.get('/api/v1/obs/visual-bridge').json()['status'] == 'stopped'
    restarted = client.post('/api/v1/obs/visual-bridge/start', json=request)
    assert restarted.status_code == 200 and restarted.json()['status'] == 'running'


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_visual_bridge_child_death_stops_supervisor(configured):
    client, scene, _, _ = configured
    first = client.post('/api/v1/obs/visual-bridge/start', json={'scene_id':scene['id'],'allow_local_clients':True}).json()
    supervisor = manager._process
    assert supervisor is not None
    children = Path(f'/proc/{supervisor.pid}/task/{supervisor.pid}/children')
    for _ in range(100):
        pids = children.read_text().split()
        if pids: break
        time.sleep(.02)
    assert len(pids) == 1
    os.kill(int(pids[0]), signal.SIGKILL)
    for _ in range(100):
        if client.get('/api/v1/obs/visual-bridge').json()['status'] == 'stopped': break
        time.sleep(.05)
    assert client.get('/api/v1/obs/visual-bridge').json()['status'] == 'stopped'
    assert port_closed(first['port'])
