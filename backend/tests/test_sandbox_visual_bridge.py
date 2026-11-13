import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.sandbox_visual_bridge import safe_current, safe_scene, static_file
from test_agent_audio_api import auth, unix_request
from test_sandbox_audio_bridge import bridge_request, start_process, stop_process
from test_visual_media import PNG, upload

VISUAL = 'v' * 43
OTHER = 'x' * 43
BRIDGE = Path(__file__).resolve().parents[1] / 'newsrs/sandbox_visual_bridge.py'


@pytest.fixture
def visual_bridge_fixture(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    asset = upload(client).json()
    other = upload(client, title='Jin%C3%A9').json()
    scene = client.post('/api/v1/visual/scenes', json={'name': 'Scéna', 'items': [
        {'asset_id': asset['id'], 'duration_seconds': 8, 'fit': 'cover', 'caption': 'Test'}]}).json()
    dist = tmp_path / 'dist'; dist.mkdir()
    for name, content in [('visual-output.html', '<html>output</html>'), ('visual.js', 'console.log(1)'), ('visual.css', 'body{}')]:
        (dist / name).write_text(content); (dist / name).chmod(0o644)
    backend = Path(__file__).resolve().parents[1]
    env = {'NEWSRS_DATA_DIR': str(tmp_path), 'HOME': str(tmp_path), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
           'PYTHONPATH': str(backend), 'NEWSRS_AGENT_VISUAL_TOKEN': VISUAL, 'NEWSRS_AGENT_VISUAL_SCENE_ID': scene['id']}
    upstream, line = start_process([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'], env)
    path = Path(line)
    try:
        for _ in range(100):
            if upstream.poll() is not None: raise AssertionError('agent API stopped')
            try:
                if unix_request(path, 'GET', f"/api/v1/visual/scenes/{scene['id']}", auth(VISUAL))[0] == 200: break
            except OSError: pass
            time.sleep(.05)
        else: raise AssertionError('agent API not ready')
        yield client, scene, asset, other, dist, env, path
    finally:
        out, err = stop_process(upstream)
        assert VISUAL not in out + err and not path.parent.exists()


def start_bridge(path, dist, scene_id, env, token=VISUAL, allow_current=False):
    command = [sys.executable, '-I', '-S', str(BRIDGE), '--socket', str(path), '--dist', str(dist),
               '--scene-id', scene_id, '--allow-local-clients']
    if allow_current: command.append('--allow-current')
    process, line = start_process(command, env, token + '\n')
    result = json.loads(line)
    from urllib.parse import urlsplit
    return process, urlsplit(result['url']).port


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_visual_bridge_serves_only_selected_scene_and_current_assets(visual_bridge_fixture):
    ordinary, scene, asset, other, dist, env, path = visual_bridge_fixture
    process, port = start_bridge(path, dist, scene['id'], env)
    scene_path = f"/api/v1/visual/scenes/{scene['id']}"
    asset_path = f"/api/v1/visual/assets/{asset['id']}/content"
    try:
        status, data, headers = bridge_request(port, 'GET', '/?newsrs_visual_scene=' + scene['id'])
        assert status == 200 and b'output' in data and "default-src 'none'" in headers['content-security-policy']
        assert bridge_request(port, 'GET', '/visual.js')[0] == 200
        assert bridge_request(port, 'GET', '/visual.css')[0] == 200
        status, data, _ = bridge_request(port, 'GET', scene_path, {'Sec-Fetch-Site': 'same-origin'})
        result = json.loads(data)
        assert status == 200 and result['id'] == scene['id'] and result['items'][0]['asset_id'] == asset['id']
        assert 'name' not in result and VISUAL.encode() not in data
        status, data, _ = bridge_request(port, 'GET', scene_path, {'Cookie': 'test_cookie=not_a_secret'})
        assert status == 200 and b'not_a_secret' not in data
        status, data, _ = bridge_request(port, 'GET', asset_path + '?cycle=1')
        assert status == 200 and data == PNG
        assert bridge_request(port, 'HEAD', asset_path)[0:2] == (200, b'')
        status, data, headers = bridge_request(port, 'GET', asset_path, {'Range': 'bytes=1-4'})
        assert status == 206 and data == PNG[1:5] and headers['content-range'] == f'bytes 1-4/{len(PNG)}'
        assert bridge_request(port, 'GET', asset_path, {'Range': 'bytes=9999-'})[0] == 416
        assert bridge_request(port, 'GET', f"/api/v1/visual/assets/{other['id']}/content")[0] == 404
        for target, headers, code in [('/api/v1/feeds', {}, 404), (asset_path + '?token=x', {}, 404),
              (asset_path, {'Origin': 'https://other.example'}, 403), (asset_path, {'Sec-Fetch-Site': 'cross-site'}, 403),
              (asset_path, {'Host': 'other.example'}, 403), (asset_path, {'Range': 'bytes=1-2,4-5'}, 400),
              (scene_path, {'X-Forwarded-For': '127.0.0.1'}, 403), ('/?newsrs_visual_scene=' + scene['id'] + '&now_playing=1', {}, 404)]:
            assert bridge_request(port, 'GET', target, headers)[0] == code
        assert bridge_request(port, 'POST', scene_path)[0] == 405
        assert ordinary.put(scene_path, json={'name': 'Prázdná', 'items': [], 'expected_revision': 1}).status_code == 200
        assert bridge_request(port, 'GET', asset_path)[0] == 404
    finally:
        out, err = stop_process(process)
    assert VISUAL not in out + err and OTHER not in out + err


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_visual_bridge_wrong_token_and_optional_current(visual_bridge_fixture):
    _, scene, _, _, dist, env, path = visual_bridge_fixture
    process, port = start_bridge(path, dist, scene['id'], env, token=OTHER, allow_current=True)
    try:
        assert bridge_request(port, 'GET', f"/api/v1/visual/scenes/{scene['id']}")[0] == 502
        assert bridge_request(port, 'GET', '/api/v1/playback/lease/current')[0] == 502
    finally:
        out, err = stop_process(process)
    assert OTHER not in out + err
    process, port = start_bridge(path, dist, scene['id'], env, allow_current=True)
    try:
        status, data, _ = bridge_request(port, 'GET', '/api/v1/playback/lease/current')
        assert status == 200 and json.loads(data) == {'reported': None}
    finally:
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_visual_bridge_exposes_only_current_overlay_images(visual_bridge_fixture):
    ordinary, scene, asset, overlay, dist, env, path = visual_bridge_fixture
    process, port = start_bridge(path, dist, scene['id'], env)
    scene_path = f"/api/v1/visual/scenes/{scene['id']}"
    image_path = f"/api/v1/visual/assets/{overlay['id']}/content"
    try:
        assert bridge_request(port, 'GET', image_path)[0] == 404
        assert ordinary.put(scene_path, json={'name': 'Logo', 'items': [{'asset_id': asset['id']}],
            'overlays': [{'asset_id': overlay['id']}], 'text_layers': [{'content': 'České zprávy'}], 'expected_revision': 1}).status_code == 200
        status, body, _ = bridge_request(port, 'GET', scene_path)
        assert status == 200 and json.loads(body)['overlays'][0]['asset_id'] == overlay['id']
        assert json.loads(body)['text_layers'][0]['content'] == 'České zprávy'
        assert bridge_request(port, 'GET', image_path)[:2] == (200, PNG)
        assert ordinary.put(scene_path, json={'name': 'Bez loga', 'items': [{'asset_id': asset['id']}],
            'overlays': [], 'expected_revision': 2}).status_code == 200
        assert bridge_request(port, 'GET', image_path)[0] == 404
    finally:
        out, err = stop_process(process)
    assert VISUAL not in out + err


def test_scene_and_now_playing_validation_discard_other_fields():
    scene_id = '00000000-0000-0000-0000-000000000001'
    item = {'asset_id': scene_id, 'media_type': 'image/png', 'duration_seconds': 5, 'fit': 'cover', 'title': 'A', 'caption': 'B', 'secret': 'x'}
    value = {'id': scene_id, 'revision': 1, 'transition': 'cut', 'items': [item], 'overlays': [], 'secret': 'x'}
    assert 'secret' not in safe_scene(value, scene_id) and 'secret' not in safe_scene(value, scene_id)['items'][0]
    assert safe_current({'reported': {'title': 'A', 'source_title': 'B', 'reported_at': 123.5, 'secret': 'x'}}) == {'reported': {'title': 'A', 'source_title': 'B', 'reported_at': 123.5}}
    for timestamp in (None, True, 0, -1, float('nan'), float('inf'), '123'):
        with pytest.raises(ValueError):
            safe_current({'reported': {'title': 'A', 'source_title': 'B', 'reported_at': timestamp}})
    for bad in ({**value, 'revision': True}, {**value, 'transition': 'invalid'}, {**value, 'items': [dict(item, media_type='text/html')]}):
        with pytest.raises(ValueError): safe_scene(bad, scene_id)
    layer = {'asset_id': scene_id, 'media_type': 'image/png', 'title': 'Logo', 'x_percent': 70, 'y_percent': 5, 'width_percent': 20, 'opacity_percent': 80, 'secret': 'x'}
    assert 'secret' not in safe_scene({**value, 'overlays': [layer]}, scene_id)['overlays'][0]
    assert safe_scene({**value, 'overlays': [dict(layer, media_type='video/mp4')]}, scene_id)['overlays'][0]['media_type'] == 'video/mp4'
    for bad in (dict(layer, media_type='text/html'), dict(layer, width_percent=0), dict(layer, x_percent=True)):
        with pytest.raises(ValueError): safe_scene({**value, 'overlays': [bad]}, scene_id)


def test_static_bundle_refuses_symlink_and_group_writable_file(tmp_path):
    asset = tmp_path / 'visual.js'; asset.write_bytes(b'valid'); asset.chmod(0o644)
    assert static_file(tmp_path, 'visual.js') == b'valid'
    asset.chmod(0o664)
    with pytest.raises(OSError): static_file(tmp_path, 'visual.js')
    asset.unlink(); target = tmp_path / 'target'; target.write_bytes(b'secret')
    asset.symlink_to(target)
    with pytest.raises(OSError): static_file(tmp_path, 'visual.js')


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize(('response', 'headers'), [
    (b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\nContent-Type: text/html\r\n\r\nEVIL', {}),
    (b'HTTP/1.1 200 OK\r\nContent-Length: 1073741825\r\nContent-Type: image/png\r\n\r\n', {}),
    (b'HTTP/1.1 206 Partial Content\r\nContent-Length: 2\r\nContent-Type: image/png\r\nContent-Range: bytes 1-2/10\r\n\r\nxx', {'Range': 'bytes=0-1'}),
    (b'HTTP/1.1 302 Found\r\nLocation: http://example.invalid/\r\nContent-Length: 0\r\n\r\n', {}),
])
def test_visual_bridge_rejects_bad_upstream_and_never_forwards_cookies(tmp_path, response, headers):
    directory = tmp_path / 'private'; directory.mkdir(mode=0o700)
    path = directory / 'fake.sock'
    dist = tmp_path / 'dist'; dist.mkdir()
    for name in ('visual-output.html', 'visual.js', 'visual.css'):
        file = dist / name; file.write_text('test'); file.chmod(0o644)
    scene_id = '00000000-0000-0000-0000-000000000001'
    observed = []
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path)); os.chmod(path, 0o600); server.listen(1); server.settimeout(5)
        def reply():
            client, _ = server.accept()
            with client:
                client.settimeout(5); data = b''
                while b'\r\n\r\n' not in data and len(data) < 16384:
                    block = client.recv(4096)
                    if not block: break
                    data += block
                observed.append(data)
                client.sendall(response)
        thread = threading.Thread(target=reply, daemon=True); thread.start()
        env = {'HOME': str(tmp_path), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
        process, port = start_bridge(path, dist, scene_id, env)
        try:
            target = f'/api/v1/visual/assets/{scene_id}/content'
            status, body, _ = bridge_request(port, 'GET', target, {**headers, 'Cookie': 'test_cookie=not_a_secret'})
            assert status == 502 and body == b''
            thread.join(5); assert not thread.is_alive()
            assert observed and b'not_a_secret' not in observed[0] and b'cookie:' not in observed[0].lower()
        finally:
            out, err = stop_process(process)
    assert VISUAL not in out + err


@pytest.mark.skipif(not sys.platform.startswith('linux') or os.environ.get('NEWSRS_TEST_FLATPAK') != '1', reason='explicit Linux Flatpak test')
def test_visual_bridge_serves_real_bundle_inside_network_isolated_flatpak(visual_bridge_fixture):
    import hashlib
    ordinary, scene, asset, other, _, env, path = visual_bridge_fixture
    overlay = upload(ordinary, title='Logo').json()
    scene_path = f"/api/v1/visual/scenes/{scene['id']}"
    assert ordinary.put(scene_path, json={'name': 'Scéna s vrstvou', 'items': [{'asset_id': asset['id']}],
        'overlays': [{'asset_id': overlay['id'], 'width_percent': 20}], 'expected_revision': 1}).status_code == 200
    dist = Path(__file__).resolve().parents[2] / 'frontend/visual-dist'
    if not (dist / 'visual.js').is_file(): pytest.fail('Run npm --prefix frontend run build:visual first')
    probe = r'''
import hashlib,json,os,select,socket,subprocess,sys,urllib.error,urllib.request
config=json.load(sys.stdin)
command=[sys.executable,'-I','-S',config['bridge'],'--socket',config['socket'],'--dist',config['dist'],
         '--scene-id',config['scene'],'--allow-local-clients']
p=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
p.stdin.write(config['token']+'\n');p.stdin.close();p.stdin=None
try:
 if not select.select([p.stdout],[],[],10)[0]:raise RuntimeError('bridge not ready')
 line=p.stdout.readline().strip()
 if not line:raise RuntimeError('bridge failed')
 root=json.loads(line)['url'];base=root.split('/?',1)[0]
 with urllib.request.urlopen(root,timeout=5) as response: html=response.read()
 with urllib.request.urlopen(base+'/visual.js',timeout=5) as response: js=response.read()
 with urllib.request.urlopen(base+'/visual.css',timeout=5) as response: css=response.read()
 with urllib.request.urlopen(base+'/api/v1/visual/scenes/'+config['scene'],timeout=5) as response: scene=json.load(response)
 with urllib.request.urlopen(base+'/api/v1/visual/assets/'+config['asset']+'/content?cycle=1',timeout=5) as response: media=response.read()
 with urllib.request.urlopen(base+'/api/v1/visual/assets/'+config['overlay']+'/content?cycle=1',timeout=5) as response: overlay=response.read()
 try: urllib.request.urlopen(base+'/api/v1/visual/assets/'+config['other']+'/content',timeout=5);other=200
 except urllib.error.HTTPError as error:other=error.code
 try:
  with socket.create_connection(('127.0.0.1',config['host_port']),timeout=.5):direct=True
 except OSError:direct=False
 try:
  with open(os.path.join(os.path.dirname(config['socket']),'write-test'),'x') as out:out.write('x')
  writable=True
 except OSError:writable=False
 result={'html_ok':b'visual.js' in html and b'visual.css' in html,'js_bytes':len(js),'css_bytes':len(css),
         'scene_id':scene['id'],'overlay_id':scene['overlays'][0]['asset_id'],'media_sha256':hashlib.sha256(media).hexdigest(),
         'overlay_sha256':hashlib.sha256(overlay).hexdigest(),'other_status':other,
         'host_tcp':direct,'directory_writable':writable}
finally:
 p.terminate();stdout,stderr=p.communicate(timeout=10)
 if config['token'] in stdout+stderr:raise RuntimeError('token exposed')
print(json.dumps(result))
'''
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sentinel:
        sentinel.bind(('127.0.0.1', 0)); sentinel.listen(1)
        with socket.create_connection(sentinel.getsockname(), timeout=2):
            incoming, _ = sentinel.accept(); incoming.close()
        config = {'socket': str(path), 'scene': scene['id'], 'asset': asset['id'], 'other': other['id'], 'overlay': overlay['id'],
                  'token': VISUAL, 'bridge': str(BRIDGE), 'dist': str(dist), 'host_port': sentinel.getsockname()[1]}
        command = ['flatpak', 'run', '--sandbox', '--no-session-bus', '--unshare=network', '--nosocket=x11',
                   '--nosocket=wayland', '--nosocket=pulseaudio', '--nodevice=all', f'--filesystem={path.parent}:ro',
                   f'--filesystem={BRIDGE}:ro', f'--filesystem={BRIDGE.with_name("parent_death.py")}:ro',
                   f'--filesystem={dist}:ro', '--command=python3',
                   'com.obsproject.Studio', '-I', '-S', '-c', probe]
        run = subprocess.run(command, input=json.dumps(config), capture_output=True, text=True, timeout=45, check=True, env=env)
    result = json.loads(run.stdout)
    assert result['html_ok'] and result['js_bytes'] > 10000 and result['css_bytes'] > 1000
    assert result['scene_id'] == scene['id'] and result['media_sha256'] == hashlib.sha256(PNG).hexdigest()
    assert result['overlay_id'] == overlay['id'] and result['overlay_sha256'] == hashlib.sha256(PNG).hexdigest()
    assert result['other_status'] == 404 and not result['host_tcp'] and not result['directory_writable']
    assert VISUAL not in run.stdout + run.stderr


@pytest.mark.skipif(not sys.platform.startswith('linux') or os.environ.get('NEWSRS_TEST_FLATPAK') != '1', reason='explicit Linux Flatpak test')
def test_flatpak_ffmpeg_decodes_synthetic_video_from_visual_bridge(visual_bridge_fixture, tmp_path):
    ordinary, scene, _, _, _, env, path = visual_bridge_fixture
    raw = tmp_path / 'synthetic.rgb'
    raw.write_bytes((b'\xff\0\0' * 16 * 16) + (b'\0\xff\0' * 16 * 16))
    video = tmp_path / 'synthetic.mp4'
    common = ['flatpak', 'run', '--sandbox', '--no-session-bus', '--unshare=network', '--nosocket=x11',
              '--nosocket=wayland', '--nosocket=pulseaudio', '--nodevice=all']
    encode = [*common, f'--filesystem={tmp_path}:rw', '--command=ffmpeg', 'com.obsproject.Studio',
              '-v', 'error', '-f', 'rawvideo', '-pixel_format', 'rgb24', '-video_size', '16x16', '-framerate', '2',
              '-i', str(raw), '-frames:v', '2', '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(video)]
    subprocess.run(encode, capture_output=True, text=True, timeout=30, check=True, env=env)
    asset = upload(ordinary, data=video.read_bytes(), title='Test-video').json()
    update = {'name': 'Video', 'items': [{'asset_id': asset['id'], 'duration_seconds': 5, 'fit': 'contain', 'caption': ''}], 'expected_revision': 1}
    assert ordinary.put(f"/api/v1/visual/scenes/{scene['id']}", json=update).status_code == 200
    dist = Path(__file__).resolve().parents[2] / 'frontend/visual-dist'
    if not (dist / 'visual.js').is_file(): pytest.fail('Run npm --prefix frontend run build:visual first')
    probe = r'''
import hashlib,json,select,subprocess,sys
c=json.load(sys.stdin)
p=subprocess.Popen([sys.executable,'-I','-S',c['bridge'],'--socket',c['socket'],'--dist',c['dist'],
 '--scene-id',c['scene'],'--allow-local-clients'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
p.stdin.write(c['token']+'\n');p.stdin.close();p.stdin=None
try:
 if not select.select([p.stdout],[],[],10)[0]:raise RuntimeError('bridge not ready')
 line=p.stdout.readline().strip()
 if not line:raise RuntimeError('bridge failed')
 base=json.loads(line)['url'].split('/?',1)[0]
 url=base+'/api/v1/visual/assets/'+c['asset']+'/content?cycle=0'
 def decode(source):
  return subprocess.run(['ffmpeg','-v','error','-i',source,'-f','rawvideo','-pix_fmt','rgb24','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,check=True).stdout
 direct=decode(c['video']);bridged=decode(url)
 result={'direct_sha256':hashlib.sha256(direct).hexdigest(),'bridge_sha256':hashlib.sha256(bridged).hexdigest(),'bytes':len(bridged)}
finally:
 p.terminate();stdout,stderr=p.communicate(timeout=10)
 if c['token'] in stdout+stderr:raise RuntimeError('token exposed')
print(json.dumps(result))
'''
    config = {'socket': str(path), 'scene': scene['id'], 'asset': asset['id'], 'token': VISUAL,
              'bridge': str(BRIDGE), 'dist': str(dist), 'video': str(video)}
    command = [*common, f'--filesystem={path.parent}:ro', f'--filesystem={BRIDGE}:ro',
               f'--filesystem={BRIDGE.with_name("parent_death.py")}:ro', f'--filesystem={dist}:ro',
               f'--filesystem={video}:ro', '--command=python3', 'com.obsproject.Studio', '-I', '-S', '-c', probe]
    run = subprocess.run(command, input=json.dumps(config), capture_output=True, text=True, timeout=60, check=True, env=env)
    result = json.loads(run.stdout)
    assert result['bytes'] == 2 * 16 * 16 * 3 and result['bridge_sha256'] == result['direct_sha256']
    assert VISUAL not in run.stdout + run.stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_visual_bridge_limits_video_overlay_to_current_scene(visual_bridge_fixture):
    ordinary, scene, asset, _, dist, env, path = visual_bridge_fixture
    video_bytes = b'\x00\x00\x00\x0cftypisom'
    video = upload(ordinary, video_bytes, 'Vrstva').json()
    process, port = start_bridge(path, dist, scene['id'], env)
    scene_path = f"/api/v1/visual/scenes/{scene['id']}"
    video_path = f"/api/v1/visual/assets/{video['id']}/content"
    try:
        assert bridge_request(port, 'GET', video_path)[0] == 404
        response = ordinary.put(scene_path, json={'name': 'Video', 'items': [{'asset_id': asset['id']}],
                                                  'overlays': [{'asset_id': video['id']}], 'expected_revision': 1})
        assert response.status_code == 200
        status, body, _ = bridge_request(port, 'GET', scene_path)
        assert status == 200 and json.loads(body)['overlays'][0]['media_type'] == 'video/mp4'
        status, body, headers = bridge_request(port, 'GET', video_path, {'Range': 'bytes=2-7'})
        assert status == 206 and body == video_bytes[2:8]
        assert headers['content-type'] == 'video/mp4'
        assert ordinary.put(scene_path, json={'name': 'Bez videa', 'items': [], 'overlays': [], 'expected_revision': 2}).status_code == 200
        assert bridge_request(port, 'GET', video_path)[0] == 404
    finally:
        out, err = stop_process(process)
    assert VISUAL not in out + err
