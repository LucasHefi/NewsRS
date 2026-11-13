"""Optional end-to-end test with a separately built synthetic VST3 bundle."""
import http.client
import hashlib
import math
import os
from pathlib import Path
import select
import signal
import shutil
import struct
import threading
import time
import wave

import pytest
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
from newsrs.models import GenerationJob
from newsrs.vst3_snapshot import stage_vst3
from test_obs_hls_runtime import configured, manager
from test_sandbox_live_audio import constant_track


@pytest.fixture(autouse=True)
def assert_backend_origin():
    expected = os.environ.get('NEWSRS_TEST_BACKEND_ROOT')
    if expected:
        import newsrs
        assert Path(newsrs.__file__).resolve().is_relative_to(Path(expected).resolve(strict=True))


def owned_descendants(root_pid):
    """Observe only processes descended from this test's own supervisor."""
    found = set(); pending = [root_pid]
    while pending:
        parent = pending.pop()
        try: threads = list((Path('/proc') / str(parent) / 'task').iterdir())
        except OSError: continue
        for thread in threads:
            try: children = (thread / 'children').read_text().split()
            except OSError: continue
            for value in children:
                pid = int(value)
                if pid not in found:
                    found.add(pid); pending.append(pid)
    return found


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
            old_session = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()['session_id']
            for bypassed in (True, False):
                assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass',
                                   json={'session_id':old_session,'bypassed':bypassed}).json() == {'state':'accepted'}
                # The synthetic delay effect is otherwise transparent; both
                # paths must stay sample-identical while changing selection.
                assert response.read(4800 * 4) == b'\2\0\2\0' * 4800
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    control = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
                    if control.get('bypassed') is bypassed and not control.get('pending'): break
                    time.sleep(.05)
                else: pytest.fail('bypass transition did not finish')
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
            new_control = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
            assert new_control['session_id'] != old_session
            assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass',
                               json={'session_id':old_session,'bypassed':True}).json() == {'state':'changed'}
            assert not client.get('/api/v1/obs/hls-bridge/live-effect-control').json()['bypassed']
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
    config['on_failure'] = 'continue'
    assert client.post('/api/v1/obs/hls-bridge/start', json=body).status_code == 422
    del config['on_failure']
    assert client.post('/api/v1/obs/hls-bridge/start', json=body, headers={'Origin':'https://untrusted.example'}).status_code == 403
    assert client.get('/api/v1/obs/hls-bridge/live-effect-status', headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
    assert client.get('/api/v1/obs/hls-bridge/live-effect-control', headers={'X-Forwarded-For':'127.0.0.1'}).status_code == 403
    assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json={'session_id':'bad','bypassed':True}).status_code == 422
    assert client.get('/api/v1/obs/hls-bridge').json()['status'] == 'stopped'


@pytest.mark.parametrize('failure_policy', ['default', 'dry'])
def test_managed_bridge_applies_real_lsp_parameter_to_stereo(configured, failure_policy):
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
    assert client.put('/api/v1/playlist/rules', json={'repeat':True,'skip_invalid':False,'expected_revision':0}).status_code == 200
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    with stage_vst3(host, plugin) as snap: signature = snap['signature']
    blocks = []
    for gain in (.3, .6):
        config = {'host_path':str(Path(host).resolve()), 'plugin_path':str(Path(plugin).resolve()),
                  'class_id':'647370206B31732020202020756E7363', 'snapshot_signature':signature,
                  'parameters':[{'id':536350147, 'value':gain}], 'confirmed':True}
        if failure_policy == 'dry': config['on_failure'] = 'dry'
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
            if gain == .3:
                control = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
                assert control['state'] == 'active' and not control['bypassed'] and not control['pending']
                session = control['session_id']
                command = {'session_id':session, 'bypassed':True}
                assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json=command,
                                   headers={'Origin':'https://untrusted.example'}).status_code == 403
                assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json={**command, 'session_id':'0' * 32}).json() == {'state':'changed'}
                assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json=command).json() == {'state':'accepted'}
                low = sum(value * value for value in blocks[-1][::2])
                for _ in range(40):
                    audio = struct.unpack('<' + 'h' * 9600, response.read(4800 * 4))
                    if sum(value * value for value in audio[::2]) > 100 * low: break
                else: pytest.fail('bypassed audio did not reach listener')
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    state = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
                    if state.get('bypassed') and not state.get('pending'): break
                    time.sleep(.01)
                assert state == {'state':'active','session_id':session,'bypassed':True,'pending':False}
                assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json=command).json() == {'state':'unchanged'}
                assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json={**command, 'bypassed':False}).json() == {'state':'accepted'}
                for _ in range(40):
                    audio = struct.unpack('<' + 'h' * 9600, response.read(4800 * 4))
                    energy = sum(value * value for value in audio[::2])
                    if 0 < energy < low * 10: break
                else: pytest.fail('effect audio did not return')
                # Test default stop while bypassed and explicit dry recovery
                # while the effect is audible.
                if hasattr(os, 'pidfd_open') and hasattr(signal, 'pidfd_send_signal'):
                    if failure_policy == 'default':
                        assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json=command).json() == {'state':'accepted'}
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        state = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
                        if state.get('bypassed') is (failure_policy == 'default') and not state.get('pending'): break
                        time.sleep(.05)
                    else: pytest.fail('effect state did not settle')
                    candidates = []
                    for pid in owned_descendants(manager._process.pid):
                        try: cmdline = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
                        except OSError: continue
                        if cmdline[0] == b'/work/vst3-host' and any(arg.startswith(b'--realtime-configured=') for arg in cmdline):
                            candidates.append(pid)
                    assert len(candidates) == 1
                    handle = os.pidfd_open(candidates[0])
                    try:
                        assert candidates[0] in owned_descendants(manager._process.pid)
                        signal.pidfd_send_signal(handle, signal.SIGSTOP)
                        deadline = time.monotonic() + 5
                        expected = 'fallback' if failure_policy == 'dry' else 'failed'
                        while time.monotonic() < deadline:
                            status = client.get('/api/v1/obs/hls-bridge/live-effect-status').json()
                            if status.get('state') == expected: break
                            time.sleep(.05)
                        assert status.get('state') == expected
                        assert client.get('/api/v1/obs/hls-bridge/live-effect-control').json() == {'state':'inactive'}
                        assert select.select([handle], [], [], 5)[0], 'stalled owned plugin remained alive'
                        if failure_policy == 'dry':
                            assert client.get('/api/v1/obs/hls-bridge/live-status').json()['phase'] == 'sending'
                            for _ in range(40):
                                audio = struct.unpack('<' + 'h' * 9600, response.read(4800 * 4))
                                if sum(value * value for value in audio[::2]) > 100 * low: break
                            else: pytest.fail('dry recovery did not reach the listener')
                            response.close(); connection.close()
                            deadline = time.monotonic() + 10
                            while time.monotonic() < deadline:
                                if client.get('/api/v1/obs/hls-bridge/live-status').json()['phase'] == 'idle': break
                                time.sleep(.05)
                            else: pytest.fail('recovered listener did not disconnect')
                            assert client.get('/api/v1/obs/hls-bridge/live-effect-status').json()['state'] == 'fallback'
                            connection = http.client.HTTPConnection('127.0.0.1', result.json()['port'], timeout=20)
                            connection.request('GET', '/live/audio.ts'); response = connection.getresponse()
                            assert response.status == 200 and response.read() == b''
                            deadline = time.monotonic() + 5
                            while time.monotonic() < deadline:
                                status = client.get('/api/v1/obs/hls-bridge/live-effect-status').json()
                                if status.get('state') == 'failed': break
                                time.sleep(.05)
                            assert status.get('state') == 'failed', 'new listener must not silently reuse dead effect'
                    finally:
                        try: signal.pidfd_send_signal(handle, signal.SIGCONT)
                        except ProcessLookupError: pass
                        os.close(handle)
        finally:
            connection.close(); client.post('/api/v1/obs/hls-bridge/stop')
    for channel in (0, 1):
        low = sum(sample * sample for sample in blocks[0][channel::2])
        high = sum(sample * sample for sample in blocks[1][channel::2])
        assert 0 < low < high / 100


@pytest.mark.parametrize('trigger,bypassed', [('removed', False), ('rejected', True), ('changed_file', True),
                                               ('skip', True), ('skip_strict', False), ('previous_removed', False),
                                               ('fallback_removed', False)])
def test_effect_reset_discards_delayed_audio_and_continues(configured, trigger, bypassed):
    host, plugin = os.environ.get('NEWSRS_TEST_VST3_HOST'), os.environ.get('NEWSRS_TEST_LONG_DELAY_PLUGIN')
    if not host or not plugin:
        pytest.skip('optional two-second synthetic VST3 fixture not configured')
    client, encoder, tmp_path = configured
    original = client.get('/api/v1/playlist').json()['entries'][0]
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, original['artifact_id']).lyric_revision_id
        queue = JobQueue(engine)
        first = constant_track(tmp_path, queue, lyric_id, 'long-delay-first', 1, seconds=3 if trigger == 'previous_removed' else 8)
        second = constant_track(tmp_path, queue, lyric_id, 'long-delay-second', 2, seconds=8)
    finally:
        engine.dispose()
    assert client.post(f"/api/v1/playlist/entries/{original['id']}/remove", json={'expected_revision':1}).status_code == 200
    entries = []
    for revision, track in enumerate((first, second), start=2):
        assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
        response = client.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':revision})
        assert response.status_code == 201
        entries.append(response.json()['entries'][-1]['id'])
    assert client.put('/api/v1/playlist/rules', json={'repeat':False,'skip_invalid':trigger != 'skip_strict','expected_revision':0}).status_code == 200
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    with stage_vst3(host, plugin) as snap: signature = snap['signature']
    config = {'host_path':str(Path(host).resolve()), 'plugin_path':str(Path(plugin).resolve()),
              'class_id':'4E5253544553544C4154454E43593031', 'snapshot_signature':signature, 'parameters':[], 'confirmed':True}
    if trigger == 'fallback_removed': config['on_failure'] = 'dry'
    started = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder),'live_vst3':config})
    assert started.status_code == 200
    connection = http.client.HTTPConnection('127.0.0.1', started.json()['port'], timeout=15)
    observations = []; done = threading.Event(); reader = None
    try:
        connection.request('GET', '/live/audio.ts'); response = connection.getresponse()
        assert response.status == 200
        def read_audio():
            try:
                while not done.is_set():
                    data = response.read(4800 * 4)
                    if not data: break
                    observations.append((time.monotonic(), set(struct.unpack('<' + 'h' * (len(data) // 2), data))))
            except (OSError, ValueError):
                pass
        reader = threading.Thread(target=read_audio, daemon=True); reader.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            control = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
            if control.get('state') == 'active' and any(1 in samples for _, samples in observations): break
            time.sleep(.03)
        else: pytest.fail('the first delayed track did not reach the listener')
        old_session = control['session_id']
        if trigger == 'fallback_removed':
            if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
                pytest.skip('pidfd support required for controlled stall')
            candidates = []
            for pid in owned_descendants(manager._process.pid):
                try: args = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
                except OSError: continue
                if args[0] == b'/work/vst3-host' and any(arg.startswith(b'--realtime=') for arg in args): candidates.append(pid)
            assert len(candidates) == 1
            handle = os.pidfd_open(candidates[0])
            try:
                assert candidates[0] in owned_descendants(manager._process.pid)
                signal.pidfd_send_signal(handle, signal.SIGSTOP)
                deadline = time.monotonic() + 6
                while time.monotonic() < deadline:
                    effect_status = client.get('/api/v1/obs/hls-bridge/live-effect-status').json()
                    if effect_status.get('state') == 'fallback': break
                    time.sleep(.03)
                assert effect_status.get('state') == 'fallback'
                assert select.select([handle], [], [], 5)[0]
            finally:
                try: signal.pidfd_send_signal(handle, signal.SIGCONT)
                except ProcessLookupError: pass
                os.close(handle)
        if bypassed:
            assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json={'session_id':old_session,'bypassed':True}).json() == {'state':'accepted'}
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                control = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
                if control.get('bypassed') and not control.get('pending'): break
                time.sleep(.03)
            else: pytest.fail('bypass was not applied')
        if trigger == 'previous_removed':
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                live = client.get('/api/v1/obs/hls-bridge/live-status').json()
                if live.get('phase') == 'sending' and live.get('entry_id') == entries[1]: break
                time.sleep(.03)
            else: pytest.fail('second track did not start')
        if trigger in ('removed', 'previous_removed', 'fallback_removed'):
            assert client.post(f'/api/v1/playlist/entries/{entries[0]}/remove', json={'expected_revision':4}).status_code == 200
        elif trigger == 'rejected':
            assert client.post(f'/api/v1/tracks/{first}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
        elif trigger == 'changed_file':
            with (tmp_path / 'music-artifacts' / f'{first}.wav').open('r+b') as changed:
                changed.seek(-1, 2); changed.write(b'\xff')
        else:
            playback = client.get('/api/v1/obs/hls-bridge/live-control').json()
            assert playback.get('entry_id') == entries[0]
            assert client.post('/api/v1/obs/hls-bridge/live-skip', json={'playback_id':playback['playback_id']}).json() == {'state':'accepted'}
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            control = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
            live = client.get('/api/v1/obs/hls-bridge/live-status').json() if trigger == 'fallback_removed' else None
            if (trigger == 'fallback_removed' and live.get('phase') == 'sending' and live.get('entry_id') == entries[1]
                    or trigger != 'fallback_removed' and (control.get('state') != 'active' or control.get('session_id') != old_session)):
                reset_seen = time.monotonic(); break
            time.sleep(.02)
        else: pytest.fail('effect did not reset after invalidation or skip')
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            control = client.get('/api/v1/obs/hls-bridge/live-effect-control').json()
            settled = (control.get('state') == 'inactive' if trigger == 'fallback_removed'
                       else control.get('state') == 'active' and control.get('session_id') != old_session)
            if settled and any(2 in s for t, s in observations if t > reset_seen + 1): break
            time.sleep(.03)
        else: pytest.fail('fresh effect or following track did not resume')
        if trigger == 'fallback_removed':
            assert client.get('/api/v1/obs/hls-bridge/live-effect-status').json()['state'] == 'fallback'
        else:
            assert control['bypassed'] is bypassed and not control['pending']
        assert client.post('/api/v1/obs/hls-bridge/live-effect-bypass', json={'session_id':old_session,'bypassed':not bypassed}).json() == {'state':'changed'}
        assert all(1 not in samples for stamp, samples in observations if stamp > reset_seen + 1)
        assert client.get('/api/v1/obs/hls-bridge/live-status').json()['phase'] != 'failed'
    finally:
        done.set()
        if connection.sock is not None:
            try: connection.sock.shutdown(2)
            except OSError: pass
        connection.close()
        if reader is not None: reader.join(timeout=3)
        assert client.post('/api/v1/obs/hls-bridge/stop').status_code == 200


@pytest.mark.parametrize('failure_policy', ['stop','dry'])
def test_changed_effect_during_reset_stops_instead_of_bypassing(configured, failure_policy):
    host, plugin = os.environ.get('NEWSRS_TEST_VST3_HOST'), os.environ.get('NEWSRS_TEST_LONG_DELAY_PLUGIN')
    if not host or not plugin:
        pytest.skip('optional two-second synthetic VST3 fixture not configured')
    client, encoder, tmp_path = configured
    initial = client.get('/api/v1/playlist').json()['entries'][0]
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, initial['artifact_id']).lyric_revision_id
        track = constant_track(tmp_path, JobQueue(engine), lyric_id, 'changed-effect-reset', 1, seconds=8)
    finally:
        engine.dispose()
    assert client.post(f"/api/v1/playlist/entries/{initial['id']}/remove", json={'expected_revision':1}).status_code == 200
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    assert client.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':2}).status_code == 201
    own_plugin = tmp_path / 'owned.vst3'; shutil.copytree(plugin, own_plugin)
    # A VST3 bundle's binary has to match its directory basename.
    binary = own_plugin / 'Contents/x86_64-linux' / (Path(plugin).stem + '.so')
    binary.rename(binary.with_name('owned.so'))
    own_host = tmp_path / 'host'; shutil.copyfile(host, own_host); own_host.chmod(0o700)
    with stage_vst3(own_host, own_plugin) as snap: signature = snap['signature']
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    config = {'host_path':str(own_host), 'plugin_path':str(own_plugin),
              'class_id':'4E5253544553544C4154454E43593031', 'snapshot_signature':signature,'parameters':[],
              'on_failure':failure_policy,'confirmed':True}
    started = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder),'live_vst3':config})
    assert started.status_code == 200
    connection = http.client.HTTPConnection('127.0.0.1', started.json()['port'], timeout=15)
    try:
        connection.request('GET', '/live/audio.ts'); response = connection.getresponse()
        assert response.status == 200 and len(response.read(4800 * 4)) == 4800 * 4
        playback = client.get('/api/v1/obs/hls-bridge/live-control').json()
        assert playback['state'] == 'playing'
        (own_plugin / 'new-resource.txt').write_text('changed after initial confirmation')
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json={'playback_id':playback['playback_id']}).json() == {'state':'accepted'}
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            status = client.get('/api/v1/obs/hls-bridge/live-effect-status').json()
            if status.get('state') == 'failed': break
            time.sleep(.03)
        assert status.get('state') == 'failed'
        assert client.get('/api/v1/obs/hls-bridge/live-effect-control').json() == {'state':'inactive'}
        assert client.get('/api/v1/obs/hls-bridge/live-status').json()['phase'] == 'failed'
    finally:
        connection.close()
        assert client.post('/api/v1/obs/hls-bridge/stop').status_code == 200


def test_stopping_bridge_during_slow_effect_reset_releases_owned_process_and_lease(configured):
    host, plugin = os.environ.get('NEWSRS_TEST_VST3_HOST'), os.environ.get('NEWSRS_TEST_SLOW_DELAY_PLUGIN')
    if not host or not plugin or not hasattr(os, 'pidfd_open'):
        pytest.skip('optional slow synthetic VST3 fixture or pidfd unavailable')
    client, encoder, tmp_path = configured
    initial = client.get('/api/v1/playlist').json()['entries'][0]
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, initial['artifact_id']).lyric_revision_id
        track = constant_track(tmp_path, JobQueue(engine), lyric_id, 'stop-slow-reset', 1, seconds=8)
    finally:
        engine.dispose()
    assert client.post(f"/api/v1/playlist/entries/{initial['id']}/remove", json={'expected_revision':1}).status_code == 200
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    assert client.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':2}).status_code == 201
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    with stage_vst3(host, plugin) as snap: signature = snap['signature']
    config = {'host_path':str(Path(host).resolve()), 'plugin_path':str(Path(plugin).resolve()),
              'class_id':'4E5253544553544C4154454E43593031','snapshot_signature':signature,'parameters':[],'confirmed':True}
    started = client.post('/api/v1/obs/hls-bridge/start', json={'allow_local_clients':True,'ffmpeg_path':str(encoder),'live_vst3':config})
    assert started.status_code == 200
    connection = http.client.HTTPConnection('127.0.0.1', started.json()['port'], timeout=15)
    handle = None
    try:
        connection.request('GET', '/live/audio.ts'); response = connection.getresponse()
        assert response.status == 200 and len(response.read(4800 * 4)) == 4800 * 4
        def effect_pids():
            found = []
            for pid in owned_descendants(manager._process.pid):
                try: args = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
                except OSError: continue
                if args[0] == b'/work/vst3-host' and any(arg.startswith(b'--realtime=') for arg in args): found.append(pid)
            return found
        before = set(effect_pids()); assert len(before) == 1
        playback = client.get('/api/v1/obs/hls-bridge/live-control').json()
        assert client.post('/api/v1/obs/hls-bridge/live-skip', json={'playback_id':playback['playback_id']}).json() == {'state':'accepted'}
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            after = set(effect_pids()) - before
            if len(after) == 1:
                candidate = after.pop()
                handle = os.pidfd_open(candidate)
                assert candidate in owned_descendants(manager._process.pid)
                break
            time.sleep(.02)
        else: pytest.fail('new effect did not reach its slow setup')
        assert client.get('/api/v1/obs/hls-bridge/live-effect-status').json()['state'] == 'resetting'
        # The stream reader can still hold PCM written before the skip. Wait
        # for five consecutive silent chunks rather than assuming the status
        # response also flushes the encoder and socket buffers.
        silent_chunks = 0
        for _ in range(15):
            chunk = response.read(4800 * 4)
            assert len(chunk) == 4800 * 4
            silent_chunks = silent_chunks + 1 if chunk == bytes(4800 * 4) else 0
            if silent_chunks == 5:
                break
        assert silent_chunks == 5, 'silent reset audio did not reach the listener'
        assert client.get('/api/v1/obs/hls-bridge/live-effect-status').json()['state'] == 'resetting'
        assert client.post('/api/v1/obs/hls-bridge/stop').json() == {'status':'stopped','port':None}
        assert select.select([handle], [], [], 7)[0], 'new owned effect survived stopping the bridge'
        assert client.get('/api/v1/playback/lease/current').json() == {'reported':None}
    finally:
        if handle is not None: os.close(handle)
        connection.close()
        assert client.post('/api/v1/obs/hls-bridge/stop').status_code == 200
