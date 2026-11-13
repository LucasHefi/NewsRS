"""Optional synthetic end-to-end rehearsal; never starts OBS or audio devices."""
import hashlib
import json
import math
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess
import sys
import time
from uuid import uuid4
import wave

import pytest
from fastapi.testclient import TestClient
from newsrs.job_queue import JobSpec
from newsrs.main import app
from test_agent_audio_api import AUDIO_TOKEN, auth, unix_request
from test_agent_visual_api import VISUAL
from test_job_queue import fixture_queue
from test_obs_scene import SceneObs
from test_sandbox_audio_bridge import BRIDGE as AUDIO_BRIDGE, start_process, stop_process
from test_sandbox_visual_bridge import BRIDGE as VISUAL_BRIDGE
from test_visual_media import PNG, upload


def synthetic_track(tmp_path, queue, spec):
    job, _ = queue.enqueue('av-rehearsal', JobSpec(spec.lyric_revision_id, 'yue2', 'model', 10, 42))
    lease = queue.claim()
    folder = tmp_path / 'music-artifacts'; folder.mkdir(mode=0o700, exist_ok=True)
    path = folder / f'{job.id}.wav'
    frames = b''.join(struct.pack('<hh', value, value) for value in
                      (int(9000 * math.sin(2 * math.pi * 440 * i / 48000)) for i in range(48000)))
    with wave.open(str(path), 'wb') as out:
        out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(frames)
    raw = path.read_bytes()
    queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                          {'bytes': len(raw), 'frames': 48000, 'sample_rate': 48000, 'channels': 2, 'sample_width': 2})
    return job.id, raw


@pytest.mark.skipif(not sys.platform.startswith('linux') or os.environ.get('NEWSRS_TEST_FLATPAK') != '1', reason='explicit synthetic Linux Flatpak rehearsal')
def test_scene_builder_urls_feed_both_bridges_in_one_flatpak(tmp_path, monkeypatch):
    _, engine, queue, spec, ordinary, *_ = fixture_queue(tmp_path, monkeypatch)
    track, wav = synthetic_track(tmp_path, queue, spec)
    assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    entry = ordinary.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()['entries'][0]['id']
    image = upload(ordinary).json()
    scene = ordinary.post('/api/v1/visual/scenes', json={'name': 'Zkušební obraz', 'items': [{'asset_id': image['id']}]}).json()
    dist = Path(__file__).resolve().parents[2] / 'frontend/visual-dist'
    if not (dist / 'visual.js').is_file(): pytest.fail('Run npm --prefix frontend run build:visual first')
    env = os.environ.copy(); env.update(NEWSRS_AGENT_AUDIO_TOKEN=AUDIO_TOKEN, NEWSRS_AGENT_VISUAL_TOKEN=VISUAL,
                                        NEWSRS_AGENT_VISUAL_SCENE_ID=scene['id'])
    server, socket_path = start_process([sys.executable, '-m', 'newsrs.agent_audio_api', '--unix'], env)
    socket_path = Path(socket_path)
    probe = r'''
import hashlib,json,select,socket,subprocess,sys,urllib.request
c=json.loads(sys.stdin.readline())
processes=[]
def launch(args, token):
 p=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
 processes.append(p);p.stdin.write(token+'\n');p.stdin.close();p.stdin=None
 if not select.select([p.stdout],[],[],10)[0]:raise RuntimeError('bridge timeout')
 line=p.stdout.readline()
 if not line:raise RuntimeError('bridge failed')
 return json.loads(line)['url']
try:
 try:
  with socket.create_connection(('127.0.0.1',c['host_port']),timeout=.5):host_accessible=True
 except OSError:host_accessible=False
 audio=launch([sys.executable,'-I','-S',c['audio_bridge'],'--socket',c['socket'],'--allow-local-clients'],c['audio_token'])
 page=launch([sys.executable,'-I','-S',c['visual_bridge'],'--socket',c['socket'],'--dist',c['dist'],
              '--scene-id',c['scene'],'--allow-local-clients'],c['visual_token'])
 print(json.dumps({'audio_port':int(audio.rsplit(':',1)[1]),'page_port':int(page.split('/?',1)[0].rsplit(':',1)[1])}),flush=True)
 urls=json.loads(sys.stdin.readline())
 if urls['page']!=page or not urls['audio'].startswith(audio+'/api/v1/playlist/entries/'):raise RuntimeError('unexpected source URLs')
 base=page.split('/?',1)[0]
 with urllib.request.urlopen(urls['page'],timeout=8) as r:html=r.read()
 with urllib.request.urlopen(base+'/api/v1/visual/scenes/'+c['scene'],timeout=8) as r:scene=json.load(r)
 image=base+'/api/v1/visual/assets/'+scene['items'][0]['asset_id']+'/content?cycle=0'
 with urllib.request.urlopen(image,timeout=8) as r:picture=r.read()
 with urllib.request.urlopen(urls['audio'],timeout=8) as r:wav=r.read()
 command=['ffmpeg','-v','error','-loop','1','-framerate','25','-i',image,'-i',urls['audio'],'-t','0.5',
          '-vf','scale=64:64','-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac','-f','matroska','pipe:1']
 mux=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=25)
 inspect=subprocess.run(['ffprobe','-v','error','-show_streams','-of','json','pipe:0'],input=mux.stdout,
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=10)
 decoded_audio=subprocess.run(['ffmpeg','-v','error','-i','pipe:0','-map','0:a:0','-f','s16le','pipe:1'],input=mux.stdout,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=10).stdout
 decoded_video=subprocess.run(['ffmpeg','-v','error','-i','pipe:0','-map','0:v:0','-frames:v','1','-f','rawvideo',
                               '-pix_fmt','rgb24','pipe:1'],input=mux.stdout,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              check=True,timeout=10).stdout
 streams=json.loads(inspect.stdout)['streams']
 print(json.dumps({'html_ok':b'visual.js' in html,'scene':scene['id'],'image_sha256':hashlib.sha256(picture).hexdigest(),
  'audio_sha256':hashlib.sha256(wav).hexdigest(),'mux_bytes':len(mux.stdout),
  'host_accessible':host_accessible,
  'decoded_audio_bytes':len(decoded_audio),'audio_nonzero':any(decoded_audio),'decoded_video_bytes':len(decoded_video),
  'video_nonzero':any(decoded_video),
  'streams':sorted((s['codec_type'],s['codec_name']) for s in streams)}),flush=True)
finally:
 for p in processes:
  p.terminate();out,err=p.communicate(timeout=10)
  if c['audio_token'] in out+err or c['visual_token'] in out+err:raise RuntimeError('secret appeared in output')
'''
    process = None
    sentinel = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        for _ in range(100):
            if server.poll() is not None: raise AssertionError('agent service stopped')
            try:
                if unix_request(socket_path, 'GET', f"/api/v1/visual/scenes/{scene['id']}", auth(VISUAL))[0] == 200: break
            except OSError: pass
            time.sleep(.05)
        else: raise AssertionError('agent service not ready')
        sentinel.bind(('127.0.0.1', 0)); sentinel.listen(1); sentinel.settimeout(2)
        with socket.create_connection(sentinel.getsockname(), timeout=2):
            connection, _ = sentinel.accept(); connection.close()
        command = ['flatpak', 'run', '--sandbox', '--no-session-bus', '--unshare=network', '--nosocket=x11',
                   '--nosocket=wayland', '--nosocket=pulseaudio', '--nodevice=all', f'--filesystem={socket_path.parent}:ro',
                   f'--filesystem={AUDIO_BRIDGE}:ro', f'--filesystem={VISUAL_BRIDGE}:ro',
                   f'--filesystem={VISUAL_BRIDGE.with_name("parent_death.py")}:ro', f'--filesystem={dist}:ro',
                   '--command=python3', 'com.obsproject.Studio', '-I', '-S', '-c', probe]
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, env=env, start_new_session=True)
        config = {'socket': str(socket_path), 'audio_bridge': str(AUDIO_BRIDGE), 'visual_bridge': str(VISUAL_BRIDGE),
                  'dist': str(dist), 'scene': scene['id'], 'audio_token': AUDIO_TOKEN, 'visual_token': VISUAL,
                  'host_port': sentinel.getsockname()[1]}
        process.stdin.write(json.dumps(config) + '\n'); process.stdin.flush()
        assert select.select([process.stdout], [], [], 20)[0], 'bridges did not start'
        ports = json.loads(process.stdout.readline())
        with SceneObs(vlc=True) as obs:
            result = TestClient(app, client=('127.0.0.1', 12345)).post('/api/v1/obs/create-visual-scene', json={'port': obs.port, 'password': 'test-password',
                'visual_scene_id': scene['id'], 'operation_id': str(uuid4()), 'page_port': ports['page_port'],
                'audio_port': ports['audio_port'], 'include_playlist_audio': True, 'show_current': False})
            assert result.status_code == 200 and result.json()['outcome'] == 'created'
            inputs = [data for name, data in obs.payloads if name == 'CreateInput']
            assert len(inputs) == 2 and inputs[1]['sceneItemEnabled'] is False
            assert not {'StartStream', 'StartRecord', 'SetCurrentProgramScene'} & set(obs.requests)
            page = inputs[0]['inputSettings']['url']; audio = inputs[1]['inputSettings']['playlist'][0]['value']
        process.stdin.write(json.dumps({'page': page, 'audio': audio}) + '\n'); process.stdin.close(); process.stdin = None
        stdout, stderr = process.communicate(timeout=45)
        assert process.returncode == 0, stderr[-1500:]
        outcome = json.loads(stdout)
        assert outcome['html_ok'] and outcome['scene'] == scene['id']
        assert not outcome['host_accessible']
        assert outcome['image_sha256'] == hashlib.sha256(PNG).hexdigest()
        assert outcome['audio_sha256'] == hashlib.sha256(wav).hexdigest()
        assert outcome['mux_bytes'] > 1000 and outcome['streams'] == [['audio', 'aac'], ['video', 'h264']]
        assert outcome['decoded_audio_bytes'] > 10000 and outcome['audio_nonzero']
        assert outcome['decoded_video_bytes'] == 64 * 64 * 3 and outcome['video_nonzero']
        assert AUDIO_TOKEN not in stdout + stderr and VISUAL not in stdout + stderr
        assert f'/entries/{entry}/audio' in audio
    finally:
        if process is not None and process.poll() is None:
            try: os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            process.communicate(timeout=10)
        sentinel.close()
        out, err = stop_process(server); engine.dispose()
        assert AUDIO_TOKEN not in out + err and VISUAL not in out + err
        assert not socket_path.parent.exists()
