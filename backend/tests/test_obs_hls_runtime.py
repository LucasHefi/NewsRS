"""Lifecycle checks for the user-controlled local audio service."""
import json
import http.client
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import struct
import sys
import time

from fastapi.testclient import TestClient
import pytest

from newsrs.main import app
from newsrs.obs_hls_runtime import HlsManager, manager, _inspect_live, _inspect_manifest, _manifest_summary
from newsrs.obs_hls_runtime import verify_ffmpeg, flatpak_ffmpeg_wrapper, flatpak_sandbox_ffmpeg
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
    # Lifecycle tests use a fake encoder. The codec preflight has its own tests.
    monkeypatch.setattr('newsrs.obs_hls_runtime.verify_ffmpeg', lambda path: True)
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


def test_capabilities_report_unsupported_system_without_starting_bridge(monkeypatch):
    from types import SimpleNamespace
    from newsrs import obs_hls_runtime
    monkeypatch.setattr(obs_hls_runtime, 'sys', SimpleNamespace(platform='darwin'))
    client = TestClient(app, client=('127.0.0.1', 12345))
    result = client.get('/api/v1/obs/hls-bridge/capabilities')
    assert result.status_code == 200 and result.json() == {'available': False}
    assert result.headers['cache-control'] == 'private, no-store'
    assert client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients': True}).status_code == 409


def test_failed_windows_process_can_be_cleaned_up_with_broken_stdin():
    class BrokenInput:
        closed = False
        def close(self): raise OSError('broken pipe')
    class ExitedProcess:
        stdin = BrokenInput()
        stdout = None
        def poll(self): return 2
        def wait(self, timeout): return 2
    HlsManager._stop_process(ExitedProcess())


def test_windows_capability_and_start_dispatch(monkeypatch):
    from types import SimpleNamespace
    from newsrs import obs_hls_runtime
    monkeypatch.setattr(obs_hls_runtime, 'sys', SimpleNamespace(platform='win32'))
    calls = []
    monkeypatch.setattr(obs_hls_runtime.manager, '_start_windows',
                        lambda *args: calls.append(args) or {'status':'running', 'port':12345})
    client = TestClient(app, client=('127.0.0.1', 12345))
    assert client.get('/api/v1/obs/hls-bridge/capabilities').json() == {'available':True, 'platform':'windows'}
    response = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True})
    assert response.status_code == 200 and response.json() == {'status':'running', 'port':12345}
    assert calls == [(None, 'system', None)]


def test_windows_lifecycle_manager_starts_once_and_stops_cooperatively(monkeypatch, tmp_path):
    import io
    from contextlib import nullcontext
    from types import SimpleNamespace
    from newsrs import obs_hls_runtime
    from newsrs import windows_files
    class Input(io.BytesIO):
        def close(self):
            self.final = self.getvalue()
            super().close()
    class Process:
        def __init__(self):
            self.stdin = Input()
            self.stdout = io.BytesIO(b'{"status":"running","port":12345}\n{"state":"idle"}\n{"state":"changed"}\n'
                                     b'{"state":"disabled","latency_frames":null,"clipped_samples":0}\n{"state":"inactive"}\n{"state":"changed"}\n')
            self.alive = True
        def poll(self): return None if self.alive else 0
        def wait(self, timeout=None): self.alive = False; return 0
        def kill(self): self.alive = False
    process = Process()
    calls = []
    monkeypatch.setattr(obs_hls_runtime, 'sys', SimpleNamespace(platform='win32', _base_executable='python'))
    monkeypatch.setattr(obs_hls_runtime, 'find_ffmpeg', lambda _: tmp_path / 'ffmpeg.exe')
    monkeypatch.setattr(obs_hls_runtime, 'default_database_path', lambda: tmp_path / 'newsrs.sqlite3')
    monkeypatch.setattr(windows_files, 'hold_directory', lambda _: nullcontext())
    monkeypatch.setattr(windows_files, 'require_private_directory_acl', lambda _: None)
    monkeypatch.setattr(obs_hls_runtime.subprocess, 'Popen', lambda *args, **kwargs: calls.append(kwargs) or process)
    monkeypatch.setenv('NEWSRS_AGENT_AUDIO_TOKEN', 'must-not-be-inherited')
    manager = HlsManager()
    assert manager._start_windows(None) == {'status':'running', 'port':12345}
    assert manager._start_windows(None) == {'status':'running', 'port':12345}
    assert len(calls) == 1 and 'NEWSRS_AGENT_AUDIO_TOKEN' not in calls[0]['env']
    assert manager.control('snapshot') == {'state':'idle'}
    assert manager.control('skip', 'a' * 32) == {'state':'changed'}
    assert manager.control('effect') == {'state':'disabled', 'latency_frames':None, 'clipped_samples':0}
    assert manager.control('effect-control') == {'state':'inactive'}
    assert manager.control('effect-bypass', session_id='a' * 32, bypassed=True) == {'state':'changed'}
    assert manager.stop() == {'status':'stopped', 'port':None}
    assert process.stdin.final == (b'{"op":"snapshot"}\n{"op":"skip","playback_id":"' + b'a' * 32 +
                                   b'"}\n{"op":"effect"}\n{"op":"effect-control"}\n{"op":"effect-bypass","session_id":"' + b'a' * 32 + b'","bypassed":true}\nstop\n')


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
def test_playlist_check_reads_real_manifest_and_reflects_revocation(configured):
    client, encoder, tmp_path = configured
    marker = tmp_path / 'encoder-used'
    encoder.write_text('#!/usr/bin/python3\nimport sys\nfrom pathlib import Path\n'
                       'if "-version" in sys.argv: sys.exit(0)\n'
                       f'Path({str(marker)!r}).touch()\n'
                       'sys.stdin.buffer.read()\nsys.stdout.buffer.write(b"synthetic-ts")\n')
    assert client.get('/api/v1/obs/hls-bridge/check-playlist').json() == {'state': 'stopped'}
    assert client.get('/api/v1/obs/hls-bridge/live-status').json() == {'state': 'stopped'}
    assert client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)}).status_code == 200
    assert client.get('/api/v1/obs/hls-bridge/live-status').json() == {'state':'ready','phase':'idle','entry_id':None,'skipped':0,'last_skipped_entry_id':None}
    result = client.get('/api/v1/obs/hls-bridge/check-playlist')
    assert result.json() == {'state':'ready', 'revision':1, 'entries':1}
    assert result.headers['cache-control'] == 'no-store' and not marker.exists()
    entry = client.get('/api/v1/playlist').json()['entries'][0]
    track = entry['artifact_id']
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
    assert client.get('/api/v1/obs/hls-bridge/check-playlist').json() == {'state':'not_ready'}
    assert client.post(f"/api/v1/playlist/entries/{entry['id']}/remove", json={'expected_revision':1}).status_code == 200
    assert client.get('/api/v1/obs/hls-bridge/check-playlist').json() == {'state':'not_ready'}
    remote = TestClient(app, client=('203.0.113.8', 12345))
    assert remote.get('/api/v1/obs/hls-bridge/live-status').status_code == 403
    assert remote.get('/api/v1/obs/hls-bridge/check-playlist').status_code == 403
    assert client.get('/api/v1/obs/hls-bridge/check-playlist', headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
    assert not marker.exists()


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
@pytest.mark.parametrize('ending', ['disconnect', 'stop_bridge'])
def test_managed_live_bridge_reports_current_track_and_releases_lease(configured, ending):
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue
    from newsrs.models import GenerationJob
    from test_sandbox_live_audio import constant_track

    client, encoder, tmp_path=configured
    playlist=client.get('/api/v1/playlist').json()
    first=playlist['entries'][0]
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id=session.get(GenerationJob,first['artifact_id']).lyric_revision_id
        track=constant_track(tmp_path,JobQueue(engine),lyric_id,'managed-lease',2,seconds=3)
        assert client.post(f"/api/v1/playlist/entries/{first['id']}/remove",json={'expected_revision':1}).status_code==200
        assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
        added=client.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':2})
        assert added.status_code==201
        entry=added.json()['entries'][0]['id']
    finally:
        engine.dispose()
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    started=client.post('/api/v1/obs/hls-bridge/start',json={'allow_local_clients':True,'ffmpeg_path':str(encoder)})
    assert started.status_code==200
    connection=http.client.HTTPConnection('127.0.0.1',started.json()['port'],timeout=5)
    try:
        connection.request('GET','/live/audio.ts');response=connection.getresponse()
        assert response.status==200 and response.read(400)==b'\2\0\2\0'*100
        assert client.get('/api/v1/playback/lease/current').json()['reported']['entry_id']==entry
        assert client.post('/api/v1/playback/lease/acquire').status_code==409
        observed=client.get('/api/v1/obs/hls-bridge/live-status').json()
        assert observed['state']=='ready' and observed['phase']=='sending' and observed['entry_id']==entry
        if ending=='disconnect':
            response.close();connection.close()
            deadline=time.monotonic()+6
            while time.monotonic()<deadline:
                if client.get('/api/v1/obs/hls-bridge/live-status').json().get('phase')=='idle': break
                time.sleep(.1)
            else: pytest.fail('managed live client did not release its lease')
        else:
            assert client.post('/api/v1/obs/hls-bridge/stop').json()=={'status':'stopped','port':None}
        assert client.get('/api/v1/playback/lease/current').json()=={'reported':None}
        renewed=client.post('/api/v1/playback/lease/acquire')
        assert renewed.status_code==200
        assert client.post('/api/v1/playback/lease/release',json={'token':renewed.json()['token']}).json()=={'released':True}
    finally:
        connection.close()
        assert client.post('/api/v1/obs/hls-bridge/stop').status_code==200


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_live_skip_targets_one_occurrence_without_changing_playlist(configured):
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue
    from newsrs.models import GenerationJob
    from test_sandbox_live_audio import constant_track

    client, encoder, tmp_path = configured
    existing = client.get('/api/v1/playlist').json()['entries'][0]
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, existing['artifact_id']).lyric_revision_id
        tracks = [constant_track(tmp_path, JobQueue(engine), lyric_id, f'manual-skip-{i}', i, seconds=10)
                  for i in (2, 3)]
    finally:
        engine.dispose()
    assert client.post(f"/api/v1/playlist/entries/{existing['id']}/remove", json={'expected_revision': 1}).status_code == 200
    for index, track in enumerate(tracks):
        assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved', 'expected_sequence':0}).status_code == 201
        assert client.post('/api/v1/playlist/entries', json={'artifact_id':track, 'expected_revision':index + 2}).status_code == 201
    assert client.put('/api/v1/playlist/rules', json={'repeat':True, 'skip_invalid':False, 'expected_revision':0}).status_code == 200
    before = client.get('/api/v1/playlist').json()
    first, second = [entry['id'] for entry in before['entries']]
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    started = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True, 'ffmpeg_path':str(encoder)}).json()
    connection = http.client.HTTPConnection('127.0.0.1', started['port'], timeout=5)

    def playing(entry_id, different_from=None):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            value = client.get('/api/v1/obs/hls-bridge/live-control').json()
            if value.get('state') == 'playing' and value['entry_id'] == entry_id and value['playback_id'] != different_from:
                return value
            time.sleep(.05)
        pytest.fail(f'playback did not reach {entry_id}')

    def audible(sample):
        pattern = bytes((sample, 0, sample, 0)) * 100
        for _ in range(30):
            if pattern in response.read(19200):
                return
        pytest.fail(f'audio for sample {sample} did not reach the listener')

    try:
        connection.request('GET', '/live/audio.ts')
        response = connection.getresponse()
        assert response.status == 200 and response.read(400) == b'\2\0\2\0' * 100
        original = playing(first)
        body = {'playback_id': original['playback_id']}
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json=body, headers={'Origin':'https://evil.example'}).status_code == 403
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json=body, headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
        assert TestClient(app, client=('203.0.113.8', 12345)).post('/api/v1/obs/hls-bridge/live-skip', json=body).status_code == 403
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json={'playback_id':'bad'}).status_code == 422
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json=body).json() == {'state':'accepted'}
        following = playing(second)
        audible(3)
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json=body).json() == {'state':'changed'}
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json={'playback_id':following['playback_id']}).json() == {'state':'accepted'}
        again = playing(first, original['playback_id'])
        audible(2)
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json=body).json() == {'state':'changed'}
        assert client.get('/api/v1/obs/hls-bridge/live-control').json()['playback_id'] == again['playback_id']
        assert client.get('/api/v1/playlist').json() == before
    finally:
        connection.close()
        assert client.post('/api/v1/obs/hls-bridge/stop').status_code == 200


def test_uncertain_skip_is_not_retried_and_control_is_closed():
    class Process:
        def poll(self):
            return None

    class LostReply:
        def __init__(self):
            self.sent = []
            self.closed = False

        def sendall(self, data):
            self.sent.append(json.loads(data))

        def recv(self, _size):
            raise TimeoutError('reply lost after request')

        def close(self):
            self.closed = True

    local = HlsManager()
    channel = LostReply()
    local._process = Process()
    local._control = channel
    assert local.control('skip', 'a' * 32) == {'state':'unavailable'}
    assert local.control('skip', 'a' * 32) == {'state':'unavailable'}
    assert channel.sent == [{'op':'skip', 'playback_id':'a' * 32}]
    assert channel.closed


def test_manifest_summary_rejects_mixed_or_untrusted_content():
    first = '00000000-0000-4000-8000-000000000001'
    second = '00000000-0000-4000-8000-000000000002'
    def document(paths):
        return ('#EXTM3U\n#EXT-X-VERSION:3\n' +
                ''.join('#EXTINF:1.000000,\n' + path + '\n' for path in paths) + '#EXT-X-ENDLIST\n').encode()
    assert _manifest_summary(document([f'/hls/12/0/{first}.ts',f'/hls/12/1/{second}.ts'])) == {
        'state':'ready','revision':12,'entries':2}
    for paths in ([f'/hls/12/0/{first}.ts',f'/hls/13/1/{second}.ts'],
                  [f'/hls/12/0/{first}.ts',f'/hls/12/1/{first}.ts'],
                  [f'http://evil.invalid/hls/12/0/{first}.ts'],
                  [f'/hls/12/1/{first}.ts'], []):
        with pytest.raises(ValueError): _manifest_summary(document(paths))


def test_check_discards_result_if_bridge_changes(monkeypatch):
    class Process:
        def poll(self): return None
    instance = HlsManager()
    instance._process, instance._port = Process(), 12345
    def changed(_port):
        instance._process = Process()
        return {'state':'ready','revision':1,'entries':1}
    monkeypatch.setattr('newsrs.obs_hls_runtime._inspect_manifest', changed)
    assert instance.check_manifest() == {'state':'changed'}
    def live_changed(_port):
        instance._process = Process()
        return {'state':'ready','phase':'waiting','entry_id':None}
    monkeypatch.setattr('newsrs.obs_hls_runtime._inspect_live', live_changed)
    assert instance.check_live() == {'state':'changed'}


@pytest.mark.parametrize('value', [
    {'phase':'sending','entry_id':None,'skipped':0,'last_skipped_entry_id':None}, {'phase':'waiting','entry_id':'bad','skipped':0,'last_skipped_entry_id':None},
    {'phase':'unknown','entry_id':None,'skipped':0,'last_skipped_entry_id':None}, {'phase':'idle','entry_id':None,'skipped':0,'last_skipped_entry_id':None,'extra':1},
    {'phase':'sending','entry_id':'not-a-uuid','skipped':0,'last_skipped_entry_id':None}, {'phase':'idle','entry_id':None,'skipped':True,'last_skipped_entry_id':None},
    {'phase':'idle','entry_id':None,'skipped':1001,'last_skipped_entry_id':None}, {'phase':'waiting','entry_id':None,'skipped':1,'last_skipped_entry_id':None},
])
def test_live_inspection_rejects_malformed_bridge_status(monkeypatch, value):
    body=json.dumps(value).encode()
    class Response:
        status=200
        headers=None
        def __init__(self): self.headers=self
        def get_all(self,name,default): return [str(len(body))] if name=='Content-Length' else default
        def getheader(self,name,default=None): return 'application/json' if name=='Content-Type' else default
        def read(self,_size): return body
    class Connection:
        def __init__(self,*args,**kwargs): pass
        def request(self,*args,**kwargs): pass
        def getresponse(self): return Response()
        def close(self): pass
    monkeypatch.setattr('newsrs.obs_hls_runtime.http.client.HTTPConnection',Connection)
    assert _inspect_live(12345)=={'state':'unavailable'}


@pytest.mark.parametrize('status,content_type,length,body', [
    (200, 'text/plain', ['5'], b'hello'),
    (200, 'application/vnd.apple.mpegurl', ['300000'], b''),
    (200, 'application/vnd.apple.mpegurl', ['5', '5'], b'hello'),
    (200, 'application/vnd.apple.mpegurl', ['5'], b'ab'),
    (200, 'application/vnd.apple.mpegurl', ['5'], b'\xffabcd'),
    (302, 'application/vnd.apple.mpegurl', ['5'], b'hello'),
])
def test_bridge_check_rejects_bad_http_response(monkeypatch, status, content_type, length, body):
    class Response:
        headers = None
        def __init__(self): self.status = status; self.headers = self
        def get_all(self, name, default): return length if name == 'Content-Length' else default
        def getheader(self, name, default=None):
            return content_type if name == 'Content-Type' else default
        def read(self, _amount): return body
    class Connection:
        def request(self, *_args, **_kwargs): pass
        def getresponse(self): return Response()
        def close(self): pass
    monkeypatch.setattr('newsrs.obs_hls_runtime.http.client.HTTPConnection', lambda *_a, **_k: Connection())
    assert _inspect_manifest(12345) == {'state':'unavailable'}


def test_ffmpeg_version_alone_is_not_enough(configured, monkeypatch):
    client, encoder, _ = configured
    monkeypatch.setattr('newsrs.obs_hls_runtime.verify_ffmpeg', verify_ffmpeg)
    response = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder)})
    assert response.status_code == 409
    assert 'AAC/MPEG-TS' in response.json()['detail']
    assert client.get('/api/v1/obs/hls-bridge').json() == {'status':'stopped','port':None}


def test_ffmpeg_preflight_rejects_swapped_channels(monkeypatch, tmp_path):
    samples = b''.join(struct.pack('<hh',
        int(8192 * math.sin(2 * math.pi * 660 * i / 48000)),
        int(8192 * math.sin(2 * math.pi * 440 * i / 48000))) for i in range(12000))
    # First output is a syntactically plausible transport stream.
    packets = (b'\x47' + b'\0' * 187) * 3
    outcomes = iter([subprocess.CompletedProcess([], 0, packets),
                     subprocess.CompletedProcess([], 0, samples)])
    monkeypatch.setattr('newsrs.obs_hls_runtime.subprocess.run', lambda *args, **kwargs: next(outcomes))
    assert not verify_ffmpeg(tmp_path / 'ffmpeg')


def test_flatpak_wrapper_rejects_escaping_runtime_paths(monkeypatch, tmp_path):
    runtime = tmp_path / 'runtime'; root = runtime / 'files'
    (root / 'lib64').mkdir(parents=True); (root / 'lib/x86_64-linux-gnu').mkdir(parents=True); (root / 'bin').mkdir()
    loader = root / 'lib64/ld-linux-x86-64.so.2'; loader.write_text('#!/bin/sh\nexit 0\n'); loader.chmod(0o700)
    binary = root / 'bin/ffmpeg'; binary.write_text('#!/bin/sh\nexit 0\n'); binary.chmod(0o700)
    monkeypatch.setattr('newsrs.obs_hls_runtime.platform.machine', lambda: 'x86_64')
    monkeypatch.setattr('newsrs.obs_hls_runtime.subprocess.run', lambda *args, **kwargs:
        subprocess.CompletedProcess(args[0], 0, str(runtime)+'\n'))
    destination = tmp_path / 'output'; destination.mkdir()
    wrapper = flatpak_ffmpeg_wrapper(destination)
    assert wrapper.is_file() and wrapper.stat().st_mode & 0o777 == 0o700
    assert str(loader) in wrapper.read_text() and str(binary) in wrapper.read_text()
    wrapper.unlink(); binary.unlink(); binary.symlink_to('/bin/true')
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error: flatpak_ffmpeg_wrapper(destination)
    assert error.value.status_code == 409 and not wrapper.exists()


def test_flatpak_marker_accepts_only_this_app_and_pinned_runtime(monkeypatch, tmp_path):
    from fastapi import HTTPException
    monkeypatch.setattr('newsrs.obs_hls_runtime.platform.machine', lambda: 'x86_64')
    marker = tmp_path / 'flatpak-info'
    assert flatpak_sandbox_ffmpeg(marker) is None
    marker.write_text('[Application]\nname=io.github.LucasHefi.NewsRS\n'
                      'runtime=runtime/org.freedesktop.Platform/x86_64/26.08\n')
    assert flatpak_sandbox_ffmpeg(marker) == Path('/usr/bin/ffmpeg')
    for content in ('[Application]\nname=other\nruntime=runtime/org.freedesktop.Platform/x86_64/26.08\n',
                    '[Application]\nname=io.github.LucasHefi.NewsRS\nruntime=runtime/org.freedesktop.Platform/x86_64/25.08\n',
                    'not a valid config', 'x' * 65537):
        marker.write_text(content)
        with pytest.raises(HTTPException) as error:
            flatpak_sandbox_ffmpeg(marker)
        assert error.value.status_code == 409
    marker.unlink(); marker.symlink_to('/etc/passwd')
    with pytest.raises(HTTPException):
        flatpak_sandbox_ffmpeg(marker)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_runtime_option_inside_flatpak_uses_existing_sandbox_ffmpeg(configured, monkeypatch):
    client, encoder, _ = configured
    monkeypatch.setattr('newsrs.obs_hls_runtime.flatpak_sandbox_ffmpeg', lambda: encoder)
    monkeypatch.setattr('newsrs.obs_hls_runtime.flatpak_ffmpeg_wrapper',
                        lambda *_a: pytest.fail('Must not build a host wrapper inside Flatpak'))
    result = client.post('/api/v1/obs/hls-bridge/start', json={
        'allow_local_clients':True, 'ffmpeg_source':'flatpak_runtime'})
    assert result.status_code == 200 and result.json()['status'] == 'running'
    assert manager._ffmpeg_temp is None
    assert client.post('/api/v1/obs/hls-bridge/stop').json()['status'] == 'stopped'


def test_flatpak_source_cannot_be_combined_with_explicit_path(configured):
    client, encoder, _ = configured
    response = client.post('/api/v1/obs/hls-bridge/start', json={
        'allow_local_clients':True, 'ffmpeg_source':'flatpak_runtime', 'ffmpeg_path':str(encoder)})
    assert response.status_code == 422
    assert client.get('/api/v1/obs/hls-bridge').json() == {'status':'stopped','port':None}


def test_flatpak_temporary_launcher_removed_if_preflight_fails(configured, monkeypatch):
    client, _, _ = configured
    created = []
    def wrapper(directory):
        created.append(directory)
        path = directory / 'ffmpeg'; path.write_text('invalid'); return path
    monkeypatch.setattr('newsrs.obs_hls_runtime.flatpak_ffmpeg_wrapper', wrapper)
    response = client.post('/api/v1/obs/hls-bridge/start', json={
        'allow_local_clients':True, 'ffmpeg_source':'flatpak_runtime'})
    assert response.status_code == 409 and len(created) == 1 and not created[0].exists()
    assert client.get('/api/v1/obs/hls-bridge').json()['status'] == 'stopped'


def test_flatpak_temporary_launcher_removed_after_unexpected_exit(configured, monkeypatch):
    import shutil
    client, encoder, _ = configured
    def wrapper(directory):
        path = directory / 'ffmpeg'; shutil.copyfile(encoder, path); path.chmod(0o700); return path
    monkeypatch.setattr('newsrs.obs_hls_runtime.flatpak_ffmpeg_wrapper', wrapper)
    response = client.post('/api/v1/obs/hls-bridge/start', json={
        'allow_local_clients':True, 'ffmpeg_source':'flatpak_runtime'})
    assert response.status_code == 200
    directory = Path(manager._ffmpeg_temp.name); process = manager._process
    assert directory.is_dir()
    process.kill(); process.wait(timeout=8)
    assert client.get('/api/v1/obs/hls-bridge').json() == {'status':'stopped','port':None}
    assert not directory.exists()


@pytest.mark.skipif(not os.environ.get('NEWSRS_TEST_FLATPAK_FFMPEG'), reason='Explicit local Flatpak runtime test required')
def test_real_flatpak_runtime_managed_bridge(configured, monkeypatch):
    client, _, _ = configured
    monkeypatch.setattr('newsrs.obs_hls_runtime.verify_ffmpeg', verify_ffmpeg)
    response = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True, 'ffmpeg_source':'flatpak_runtime'})
    assert response.status_code == 200, response.text
    port = response.json()['port']
    temporary = Path(manager._ffmpeg_temp.name)
    try:
        assert (temporary / 'ffmpeg').is_file()
        status, manifest, _ = bridge_request(port, 'GET', '/hls/index.m3u8')
        assert status == 200
        segment = next(line for line in manifest.decode().splitlines() if line.startswith('/hls/'))
        status, transport, _ = bridge_request(port, 'GET', segment)
        assert status == 200 and transport[0] == 0x47 and len(transport) % 188 == 0
    finally:
        assert client.post('/api/v1/obs/hls-bridge/stop').json()['status'] == 'stopped'
    assert not temporary.exists() and port_closed(port)


@pytest.mark.skipif(not os.environ.get('NEWSRS_TEST_FFMPEG'), reason='Explicit real FFmpeg path required')
def test_real_ffmpeg_managed_bridge_encodes_approved_audio(configured, monkeypatch):
    client, _, _ = configured
    monkeypatch.setattr('newsrs.obs_hls_runtime.verify_ffmpeg', verify_ffmpeg)
    encoder = os.environ['NEWSRS_TEST_FFMPEG']
    response = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':encoder})
    assert response.status_code == 200, response.text
    port = response.json()['port']
    status, manifest, _ = bridge_request(port, 'GET', '/hls/index.m3u8')
    assert status == 200
    segment = next(line for line in manifest.decode().splitlines() if line.startswith('/hls/'))
    status, transport, _ = bridge_request(port, 'GET', segment)
    assert status == 200 and transport[0] == 0x47 and len(transport) % 188 == 0
    decoded = subprocess.run([encoder, '-nostdin', '-v', 'error', '-f', 'mpegts', '-i', 'pipe:0',
                              '-f', 's16le', '-ac', '2', '-ar', '48000', 'pipe:1'], input=transport,
                             capture_output=True, timeout=10)
    assert decoded.returncode == 0 and len(decoded.stdout) > 0
    assert client.post('/api/v1/obs/hls-bridge/stop').json()['status'] == 'stopped'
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
    assert b'NEWSRS_AGENT_AUDIO_TOKEN=' not in environment and b'NEWSRS_AGENT_PLAYLIST_TOKEN=' not in environment and b'NEWSRS_AGENT_PLAYBACK_TOKEN=' not in environment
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
    code = ('import json,time; import newsrs.obs_hls_runtime as runtime; '
            'runtime.verify_ffmpeg=lambda path: True; HlsManager=runtime.HlsManager; '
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

@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux process supervision')
def test_agent_fence_rejects_old_instance_and_database(configured):
    from fastapi import HTTPException
    from newsrs.obs_hls_runtime import StartInput
    client, encoder, _ = configured
    initial = manager.agent_context()
    def call(context, action, **kwargs):
        return manager.agent_apply_if_current(epoch=context['epoch'], dataset_tag=context['dataset_tag'], action=action, **kwargs)
    with pytest.raises(HTTPException) as wrong:
        call({**initial, 'dataset_tag':'0'*64}, 'start', start=StartInput(allow_local_clients=True, ffmpeg_path=str(encoder)))
    assert wrong.value.status_code == 409
    assert manager.status()['status'] == 'stopped'
    assert call(initial, 'start', start=StartInput(allow_local_clients=True, ffmpeg_path=str(encoder)))['status'] == 'running'
    running = manager.agent_context()
    assert running['epoch'] != initial['epoch']
    with pytest.raises(HTTPException) as stale:
        call(initial, 'stop')
    assert stale.value.status_code == 409 and manager.status()['status'] == 'running'
    assert call(running, 'stop')['status'] == 'stopped'
    stopped = manager.agent_context()
    assert stopped['epoch'] != initial['epoch'] and stopped['epoch'] != running['epoch']
    assert call(stopped, 'start', start=StartInput(allow_local_clients=True, ffmpeg_path=str(encoder)))['status'] == 'running'
    with pytest.raises(HTTPException): call(running, 'stop')
    assert manager.status()['status'] == 'running'


def test_agent_fence_checks_identity_under_manager_lock(configured, monkeypatch):
    import threading
    from fastapi import HTTPException
    client, encoder, _ = configured
    initial = manager.agent_context()
    called = []
    entered = threading.Event()
    def attempt():
        entered.set()
        try: manager.agent_apply_if_current(epoch=initial['epoch'], dataset_tag=initial['dataset_tag'], action='start', start=__import__('newsrs.obs_hls_runtime', fromlist=['StartInput']).StartInput(allow_local_clients=True, ffmpeg_path=str(encoder)))
        except HTTPException as exc: called.append(exc.status_code)
    with manager._lock:
        worker = threading.Thread(target=attempt); worker.start(); assert entered.wait(2)
        # Simulate an instance replacement while the action waits for the lock.
        manager._agent_epoch = 'f'*32 if initial['epoch'] != 'f'*32 else 'e'*32
    worker.join(5)
    assert not worker.is_alive() and called == [409]
    assert manager.status()['status'] == 'stopped'
