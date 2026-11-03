import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import threading
import time
import wave

import pytest
from test_agent_audio_api import AUDIO_TOKEN, PLAYLIST_TOKEN, PLAYBACK_TOKEN, OTHER_TOKEN, auth, unix_request
from test_job_queue import fixture_queue
from test_playlist import make_track

BRIDGE = Path(__file__).resolve().parents[1] / 'newsrs/sandbox_audio_bridge.py'


def start_process(command, env, input_text=None):
    process = subprocess.Popen(command, cwd=Path(__file__).resolve().parents[1], env=env,
                               stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if input_text is not None:
        process.stdin.write(input_text); process.stdin.close(); process.stdin = None
    if not select.select([process.stdout], [], [], 10)[0]:
        process.kill(); process.communicate(timeout=5)
        raise AssertionError('test process did not report readiness')
    line = process.stdout.readline().strip()
    if not line:
        stdout, stderr = process.communicate(timeout=5)
        raise AssertionError(f'test process did not start: {stderr}')
    return process, line


def stop_process(process):
    if process.poll() is None:
        process.terminate()
    return process.communicate(timeout=10)


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'bridge-test')
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':0}).json()['entries'][0]['id']
    expected = (tmp_path / 'music-artifacts' / f'{track}.wav').read_bytes()
    env = os.environ.copy(); env.update(NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN, NEWSRS_AGENT_PLAYLIST_TOKEN=PLAYLIST_TOKEN,
                                        NEWSRS_AGENT_PLAYBACK_TOKEN=PLAYBACK_TOKEN)
    server, line = start_process([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'], env)
    path = Path(line)
    try:
        for _ in range(100):
            if server.poll() is not None: raise AssertionError('agent API stopped')
            try:
                if unix_request(path, 'GET', '/api/v1/playlist', auth(PLAYLIST_TOKEN))[0] == 200: break
            except (OSError, http.client.HTTPException): pass
            time.sleep(.05)
        else: raise AssertionError('agent API not ready')
        yield path, entry, expected, track, ordinary, env
    finally:
        stdout, stderr = stop_process(server)
        engine.dispose()
        assert not path.parent.exists()
        assert all(token not in stdout + stderr for token in (AUDIO_TOKEN, PLAYLIST_TOKEN, PLAYBACK_TOKEN))


def bridge_request(port, method, path, headers=None):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        connection.request(method, path, headers=headers or {})
        result = connection.getresponse()
        return result.status, result.read(), {k.lower():v for k,v in result.getheaders()}
    finally:
        connection.close()


def launch_bridge(path, env, token=AUDIO_TOKEN):
    command=[sys.executable, '-I', '-S', str(BRIDGE), '--socket', str(path), '--allow-local-clients']
    process, line = start_process(command, env, token+'\n')
    result = json.loads(line)
    assert result['scope'] == 'approved-audio' and result['url'].startswith('http://127.0.0.1:')
    return process, int(result['url'].rsplit(':', 1)[1])


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_bridge_forwards_only_scoped_audio_and_ranges(prepared):
    path, entry, expected, track, ordinary, env = prepared
    process, port = launch_bridge(path, env)
    target=f'/api/v1/playlist/entries/{entry}/audio'
    try:
        status, data, headers=bridge_request(port, 'GET', target)
        assert status == 200 and data == expected and headers['content-type'] == 'audio/wav'
        assert bridge_request(port, 'HEAD', target)[0:2] == (200, b'')
        status, data, headers=bridge_request(port, 'GET', target, {'Range':'bytes=1-4'})
        assert status == 206 and data == expected[1:5] and headers['content-range'] == f'bytes 1-4/{len(expected)}'
        assert bridge_request(port, 'GET', target, {'Range':'bytes=999999-'})[0] == 416
        assert bridge_request(port, 'GET', target, {'If-Range':'"'+'f'*64+'"','Range':'bytes=1-4'})[1] == expected
        for bad, headers, expected_status in [('/api/v1/playlist', {}, 404), (target+'?token=unsafe', {}, 404),
             (target, {'Host':'untrusted.example'}, 403), (target, {'Origin':'http://untrusted.example'}, 403),
             (target, {'Sec-Fetch-Site':'cross-site'}, 403),
             (target, {'Authorization':'Bearer '+OTHER_TOKEN}, 403), (target, {'Range':'bytes=1-2,4-5'}, 400),
             (target, {'X-Forwarded-For':'127.0.0.1'}, 403)]:
            assert bridge_request(port, 'GET', bad, headers)[0] == expected_status
        assert bridge_request(port, 'POST', target)[0] == 405
        assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
        assert bridge_request(port, 'GET', target)[0] == 409
    finally:
        stdout, stderr=stop_process(process)
    assert AUDIO_TOKEN not in stdout+stderr and PLAYLIST_TOKEN not in stdout+stderr and OTHER_TOKEN not in stdout+stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_bridge_wrong_token_and_unsafe_socket_fail_closed(prepared, tmp_path):
    path, entry, _, _, _, env = prepared
    process, port=launch_bridge(path, env, OTHER_TOKEN)
    try:
        assert bridge_request(port, 'GET', f'/api/v1/playlist/entries/{entry}/audio')[0] == 502
    finally:
        stdout, stderr=stop_process(process)
    assert OTHER_TOKEN not in stdout+stderr
    link=tmp_path/'link.sock'; link.symlink_to(path)
    result=subprocess.run([sys.executable, '-I', '-S', str(BRIDGE), '--socket', str(link), '--allow-local-clients'],
                          input=AUDIO_TOKEN+'\n', capture_output=True, text=True, timeout=5, env=env)
    assert result.returncode == 2 and result.stdout == '' and AUDIO_TOKEN not in result.stderr
    result=subprocess.run([sys.executable, '-I', '-S', str(BRIDGE), '--socket', str(path)],
                          input=AUDIO_TOKEN+'\n', capture_output=True, text=True, timeout=5, env=env)
    assert result.returncode == 2 and AUDIO_TOKEN not in result.stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_bridge_rejects_fifo_audio_without_waiting(prepared, tmp_path):
    path, entry, _, track, _, env = prepared
    audio=tmp_path/'music-artifacts'/f'{track}.wav'
    audio.unlink(); os.mkfifo(audio)
    process, port=launch_bridge(path, env)
    try:
        assert bridge_request(port, 'GET', f'/api/v1/playlist/entries/{entry}/audio')[0] == 409
    finally:
        stdout, stderr=stop_process(process)
    assert AUDIO_TOKEN not in stdout+stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize('response', [
    b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\nContent-Type: text/html\r\nETag: "' + b'a'*64 + b'"\r\n\r\nEVIL',
    b'HTTP/1.1 200 OK\r\nContent-Length: 999999999\r\nContent-Type: audio/wav\r\nETag: "' + b'a'*64 + b'"\r\n\r\n',
    b'HTTP/1.1 206 Partial Content\r\nContent-Length: 4\r\nContent-Type: audio/wav\r\nETag: "' + b'a'*64 + b'"\r\nContent-Range: bytes 0-9/10\r\n\r\nEVIL',
    b'HTTP/1.1 302 Found\r\nLocation: http://example.invalid/\r\nContent-Length: 0\r\n\r\n',
])
def test_bridge_rejects_untrusted_upstream_headers(tmp_path, response):
    directory=tmp_path/'private'; directory.mkdir(mode=0o700)
    path=directory/'fake.sock'
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as server:
        server.bind(str(path));os.chmod(path,0o600);server.listen(1);server.settimeout(5)
        def reply():
            client,_=server.accept()
            with client:
                client.settimeout(5)
                data=b''
                while b'\r\n\r\n' not in data and len(data)<16384:
                    block=client.recv(4096)
                    if not block: break
                    data+=block
                client.sendall(response)
        thread=threading.Thread(target=reply,daemon=True);thread.start()
        process,port=launch_bridge(path,os.environ.copy())
        try:
            status, body, _=bridge_request(port,'GET','/api/v1/playlist/entries/12345678-1234-4234-8234-123456789abc/audio')
            assert status == 502 and body == b''
            thread.join(5); assert not thread.is_alive()
        finally:
            stdout,stderr=stop_process(process)
        assert AUDIO_TOKEN not in stdout+stderr and 'EVIL' not in stdout+stderr


@pytest.mark.skipif(not sys.platform.startswith('linux') or os.environ.get('NEWSRS_TEST_FLATPAK') != '1', reason='explicit Linux Flatpak test')
def test_ffmpeg_reads_bridge_http_inside_network_isolated_flatpak(prepared):
    path, entry, expected, _, _, env = prepared
    with wave.open(io.BytesIO(expected), 'rb') as audio:
        pcm = audio.readframes(audio.getnframes())
    probe=r'''
import hashlib,json,os,select,socket,subprocess,sys,urllib.request
config=json.load(sys.stdin)
p=subprocess.Popen([sys.executable,'-I','-S',config['bridge'],'--socket',config['socket'],'--allow-local-clients'],
 stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
p.stdin.write(config['token']+'\n');p.stdin.close();p.stdin=None
try:
 if not select.select([p.stdout],[],[],10)[0]:raise RuntimeError('bridge not ready')
 line=p.stdout.readline().strip()
 if not line:raise RuntimeError('bridge failed to start: '+p.stderr.read()[-500:])
 base=json.loads(line)['url']; url=base+'/api/v1/playlist/entries/'+config['entry']+'/audio'
 try:
  with socket.create_connection(('127.0.0.1',config['host_port']),timeout=.5):direct=True
 except OSError:direct=False
 try:
  with open(os.path.join(os.path.dirname(config['socket']),'write-test'),'x') as f:f.write('synthetic')
  writable=True
 except OSError:writable=False
 with urllib.request.urlopen(urllib.request.Request(url,headers={'Range':'bytes=1-4'}),timeout=5) as response:
  status=response.status;partial=response.read()
 decoded=subprocess.run(['ffmpeg','-v','error','-i',url,'-f','s16le','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,check=True)
 result={'host_tcp':direct,'directory_writable':writable,'partial_status':status,'partial_hex':partial.hex(),
         'pcm_sha256':hashlib.sha256(decoded.stdout).hexdigest()}
finally:
 p.terminate();stdout,stderr=p.communicate(timeout=10)
 if config['token'] in stdout+stderr:raise RuntimeError('token exposed')
print(json.dumps(result))
'''
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sentinel:
        sentinel.bind(('127.0.0.1',0)); sentinel.listen(1)
        with socket.create_connection(sentinel.getsockname(),timeout=2):
            incoming,_=sentinel.accept(); incoming.close()
        config={'socket':str(path),'entry':entry,'token':AUDIO_TOKEN,'bridge':str(BRIDGE),'host_port':sentinel.getsockname()[1]}
        command=['flatpak','run','--sandbox','--no-session-bus','--unshare=network','--nosocket=x11',
                 '--nosocket=wayland','--nosocket=pulseaudio','--nodevice=all',f'--filesystem={path.parent}:ro',
                 f'--filesystem={BRIDGE}:ro','--command=python3','com.obsproject.Studio','-I','-S','-c',probe]
        run=subprocess.run(command,input=json.dumps(config),capture_output=True,text=True,timeout=45,check=True,env=env)
    result=json.loads(run.stdout)
    assert result == {'host_tcp':False,'directory_writable':False,'partial_status':206,'partial_hex':expected[1:5].hex(),
                      'pcm_sha256':hashlib.sha256(pcm).hexdigest()}
    assert AUDIO_TOKEN not in run.stdout+run.stderr and PLAYLIST_TOKEN not in run.stdout+run.stderr
