"""Optional end-to-end test with a separately built synthetic VST3 bundle."""
import http.client
import hashlib
import math
import os
from pathlib import Path
import struct
import time
import wave

import pytest
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
from newsrs.models import GenerationJob
from newsrs.vst3_snapshot import stage_vst3
from test_obs_hls_runtime import configured
from test_sandbox_live_audio import constant_track


@pytest.fixture(autouse=True)
def assert_backend_origin():
    expected = os.environ.get('NEWSRS_TEST_BACKEND_ROOT')
    if expected:
        import newsrs
        assert Path(newsrs.__file__).resolve().is_relative_to(Path(expected).resolve(strict=True))


@pytest.mark.parametrize('variant', [1, 2])
def test_managed_bridge_runs_isolated_realtime_effect_or_stops_on_latency_change(configured, variant):
    host = os.environ.get('NEWSRS_TEST_VST3_HOST')
    plugin = os.environ.get('NEWSRS_TEST_VST3_PLUGIN')
    if not host or not plugin:
        pytest.skip('optional compiled realtime synthetic VST3 fixture not configured')
    client, encoder, tmp_path = configured
    original = client.get('/api/v1/playlist').json()['entries'][0]
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, original['artifact_id']).lyric_revision_id
        track = constant_track(tmp_path, JobQueue(engine), lyric_id, 'live-effect-test', 2, seconds=3)
    finally:
        engine.dispose()
    assert client.post(f"/api/v1/playlist/entries/{original['id']}/remove", json={'expected_revision':1}).status_code == 200
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    assert client.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':2}).status_code == 201
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    with stage_vst3(host, plugin) as snap:
        signature = snap['signature']
    config = {'host_path':str(Path(host).resolve()), 'plugin_path':str(Path(plugin).resolve()),
              'class_id':('NRSTESTLATENCY0' + str(variant)).encode().hex().upper(),
              'snapshot_signature':signature, 'parameters':[], 'confirmed':True}
    body = {'allow_local_clients':True, 'ffmpeg_path':str(encoder), 'live_vst3':config}
    started = client.post('/api/v1/obs/hls-bridge/start', json=body)
    assert started.status_code == 200
    assert client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True, 'ffmpeg_path':str(encoder)}).status_code == 409
    changed = {**config, 'class_id':'0' * 32}
    assert client.post('/api/v1/obs/hls-bridge/start', json={**body, 'live_vst3':changed}).status_code == 409
    assert client.get('/api/v1/obs/hls-bridge/live-effect-status').json()['state'] == 'ready'
    connection = http.client.HTTPConnection('127.0.0.1', started.json()['port'], timeout=20)
    try:
        connection.request('GET', '/live/audio.ts')
        response = connection.getresponse()
        assert response.status == 200
        if variant == 1:
            data = response.read(4800 * 4)
            assert data == bytes(513 * 4) + b'\2\0\2\0' * (4800 - 513)
            status = client.get('/api/v1/obs/hls-bridge/live-effect-status').json()
            assert status == {'state':'active', 'latency_frames':513, 'clipped_samples':0}
            response.close(); connection.close()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if client.get('/api/v1/obs/hls-bridge/live-status').json().get('phase') == 'idle': break
                time.sleep(.05)
            else: pytest.fail('first listener did not disconnect')
            assert client.get('/api/v1/obs/hls-bridge/live-effect-status').json()['state'] == 'ready'
            connection = http.client.HTTPConnection('127.0.0.1', started.json()['port'], timeout=20)
            connection.request('GET', '/live/audio.ts')
            response = connection.getresponse()
            assert response.status == 200
            # The new effect starts with empty delay state; an interrupted
            # track is replayed from its beginning by the existing bridge.
            assert response.read(4800 * 4) == bytes(513 * 4) + b'\2\0\2\0' * (4800 - 513)
        else:
            assert response.read() == b''
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                status = client.get('/api/v1/obs/hls-bridge/live-effect-status').json()
                if status['state'] == 'failed': break
                time.sleep(.05)
            assert status['state'] == 'failed'
            assert client.get('/api/v1/obs/hls-bridge/live-status').json()['phase'] == 'failed'
    finally:
        connection.close()
        assert client.post('/api/v1/obs/hls-bridge/stop').status_code == 200


def test_live_effect_configuration_requires_explicit_local_confirmation(configured):
    client, encoder, _ = configured
    config = {'host_path':'/tmp/vst3-host', 'plugin_path':'/tmp/example.vst3', 'class_id':'0' * 32,
              'snapshot_signature':'a' * 64, 'parameters':[], 'confirmed':False}
    body = {'allow_local_clients':True, 'ffmpeg_path':str(encoder), 'live_vst3':config}
    assert client.post('/api/v1/obs/hls-bridge/start', json=body).status_code == 422
    config['confirmed'] = True
    config['parameters'] = [{'id':1, 'value':0.1}, {'id':1, 'value':0.3}]
    assert client.post('/api/v1/obs/hls-bridge/start', json=body).status_code == 422
    config['parameters'] = []
    assert client.post('/api/v1/obs/hls-bridge/start', json=body, headers={'Origin':'https://untrusted.example'}).status_code == 403
    assert client.get('/api/v1/obs/hls-bridge/live-effect-status', headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
    assert client.get('/api/v1/obs/hls-bridge').json()['status'] == 'stopped'


def test_managed_bridge_applies_real_lsp_parameter_to_stereo(configured):
    host, plugin = os.environ.get('NEWSRS_TEST_VST3_HOST'), os.environ.get('NEWSRS_TEST_LSP_PLUGIN')
    if not host or not plugin:
        pytest.skip('optional compiled host and LSP VST3 not configured')
    client, encoder, tmp_path = configured
    original = client.get('/api/v1/playlist').json()['entries'][0]
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, original['artifact_id']).lyric_revision_id
        queue = JobQueue(engine)
        job, _ = queue.enqueue('live-real-effect', JobSpec(lyric_id, 'yue2', 'model', 10, 42))
        lease = queue.claim()
        path = tmp_path / 'music-artifacts' / f'{job.id}.wav'
        pcm = b''.join(struct.pack('<hh', round(12000 * math.sin(2 * math.pi * 440 * n / 48000)),
                                  round(8000 * math.sin(2 * math.pi * 660 * n / 48000))) for n in range(48000 * 2))
        with wave.open(str(path), 'wb') as output:
            output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000); output.writeframes(pcm)
        raw = path.read_bytes()
        queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                              {'bytes':len(raw), 'frames':96000, 'sample_rate':48000, 'channels':2, 'sample_width':2})
    finally:
        engine.dispose()
    assert client.post(f"/api/v1/playlist/entries/{original['id']}/remove", json={'expected_revision':1}).status_code == 200
    assert client.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    assert client.post('/api/v1/playlist/entries', json={'artifact_id':job.id,'expected_revision':2}).status_code == 201
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    with stage_vst3(host, plugin) as snap: signature = snap['signature']
    blocks = []
    for gain in (.3, .6):
        config = {'host_path':str(Path(host).resolve()), 'plugin_path':str(Path(plugin).resolve()),
                  'class_id':'647370206B31732020202020756E7363', 'snapshot_signature':signature,
                  'parameters':[{'id':536350147, 'value':gain}], 'confirmed':True}
        result = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True, 'ffmpeg_path':str(encoder), 'live_vst3':config})
        assert result.status_code == 200
        connection = http.client.HTTPConnection('127.0.0.1', result.json()['port'], timeout=20)
        try:
            connection.request('GET', '/live/audio.ts'); response = connection.getresponse()
            assert response.status == 200
            block = response.read(4800 * 4)
            assert len(block) == 4800 * 4
            blocks.append(struct.unpack('<' + 'h' * 9600, block))
            assert client.get('/api/v1/obs/hls-bridge/live-effect-status').json()['state'] == 'active'
        finally:
            connection.close(); client.post('/api/v1/obs/hls-bridge/stop')
    for channel in (0, 1):
        low = sum(sample * sample for sample in blocks[0][channel::2])
        high = sum(sample * sample for sample in blocks[1][channel::2])
        assert 0 < low < high / 100
