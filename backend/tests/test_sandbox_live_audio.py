"""Contracts for the experimental live stream using disposable agent data."""
import http.client
import hashlib
import json
import sqlite3
import sys
import time
import wave

import pytest

from test_sandbox_audio_bridge import bridge_request, prepared, stop_process
from test_sandbox_hls_bridge import append_approved, enable_auto, start_hls
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
from newsrs.models import GenerationJob
from sqlalchemy.orm import Session


@pytest.fixture
def pcm_encoder(tmp_path):
    encoder = tmp_path / 'passthrough'
    encoder.write_text('#!/usr/bin/python3\nimport os\nwhile True:\n b=os.read(0,4096)\n if not b: break\n os.write(1,b)\n')
    encoder.chmod(0o700)
    return encoder


def open_live(port):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    connection.request('GET', '/live/audio.ts')
    return connection, connection.getresponse()


def constant_track(tmp_path, queue, lyric_id, name, sample, seconds=1):
    job, _ = queue.enqueue(name, JobSpec(lyric_id, 'yue2', 'model', 10, 42))
    lease = queue.claim()
    path = tmp_path / 'music-artifacts' / f'{job.id}.wav'
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(2); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(bytes([sample, 0, sample, 0]) * (48000 * seconds))
    raw = path.read_bytes()
    queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                          {'bytes':len(raw), 'frames':48000 * seconds, 'sample_rate':48000, 'channels':2, 'sample_width':2})
    return job.id


def make_live_sequence(tmp_path, client, first, entry):
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, first).lyric_revision_id
        queue = JobQueue(engine)
        tracks = [constant_track(tmp_path, queue, lyric_id, 'editing-' + str(i), i, 4 if i == 1 else 1) for i in range(1, 5)]
        assert client.post(f'/api/v1/playlist/entries/{entry}/remove', json={'expected_revision': 1}).status_code == 200
        ids = []
        for index, track in enumerate(tracks, 2):
            assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
            if index < 5:
                result = client.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':index})
                assert result.status_code == 201
                ids.append(result.json()['entries'][-1]['id'])
        return tracks, ids
    finally:
        engine.dispose()


def reconnect_live(port):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        candidate, response = open_live(port)
        if response.status == 200:
            return candidate, response
        assert response.status == 503
        candidate.close()
        time.sleep(.1)
    pytest.fail('live stream slot remained occupied after disconnect')


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize('coordinate', [False, True])
def test_reconnect_replays_interrupted_track_but_not_completed_tracks(prepared, tmp_path, pcm_encoder, coordinate):
    path, entry, _, first, client, env = prepared
    _, ids = make_live_sequence(tmp_path, client, first, entry)
    process, port = start_hls(path, env, pcm_encoder, coordinate=coordinate)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200
        assert response.read(4 * 192000) == b'\1\0\1\0' * (4 * 48000)
        assert response.read(400) == b'\2\0\2\0' * 100
        response.close(); connection.close(); connection = None
        # Ensure the prior handler has released its slot before editing the
        # playlist. The interrupted occurrence should take precedence over
        # the new order, but completed entries must remain consumed.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if json.loads(bridge_request(port, 'GET', '/live/status')[1])['phase'] == 'idle':
                break
            time.sleep(.1)
        else:
            pytest.fail('old listener did not disconnect')
        assert client.put('/api/v1/playlist/order', json={'entry_ids':[ids[2], ids[1], ids[0]], 'expected_revision':5}).status_code == 200
        connection, response = reconnect_live(port)
        assert response.read(192000) == b'\2\0\2\0' * 48000
        assert response.read(192000) == b'\3\0\3\0' * 48000
        assert response.read(19200) == bytes(19200)
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_reconnect_skips_removed_interrupted_track_and_bridge_restart_resets_progress(prepared, tmp_path, pcm_encoder):
    path, entry, _, first, client, env = prepared
    _, ids = make_live_sequence(tmp_path, client, first, entry)
    process, port = start_hls(path, env, pcm_encoder, coordinate=True)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.read(4 * 192000) == b'\1\0\1\0' * (4 * 48000)
        assert response.read(400) == b'\2\0\2\0' * 100
        response.close(); connection.close(); connection = None
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if json.loads(bridge_request(port, 'GET', '/live/status')[1])['phase'] == 'idle':
                break
            time.sleep(.1)
        else:
            pytest.fail('old listener did not disconnect')
        assert client.post(f'/api/v1/playlist/entries/{ids[1]}/remove', json={'expected_revision':5}).status_code == 200
        connection, response = reconnect_live(port)
        assert response.read(192000) == b'\3\0\3\0' * 48000
        assert response.read(19200) == bytes(19200)
        response.close(); connection.close(); connection = None
        stop_process(process); process = None
        process, port = start_hls(path, env, pcm_encoder, coordinate=True)
        connection, response = open_live(port)
        assert response.status == 200
        assert response.read(400) == b'\1\0\1\0' * 100
    finally:
        if connection is not None: connection.close()
        if process is not None: stop_process(process)


def test_live_resume_rejects_playlist_rollback_or_replaced_identity():
    from newsrs.sandbox_hls_bridge import BridgeError, HlsServer
    import threading
    server = HlsServer.__new__(HlsServer)
    server.live_lock = threading.Lock()
    token = server.live_session = object()
    entries = (('a', 10, 0, True), ('b', 20, 10, True))
    server.live_checkpoint = (3, entries, frozenset({'a'}), frozenset(), True, 'b')
    assert server.resume_live(token, (4, (entries[1], entries[0]))) == server.live_checkpoint
    with pytest.raises(BridgeError) as rollback:
        server.resume_live(token, (2, entries))
    assert rollback.value.status == 409
    with pytest.raises(BridgeError) as replaced:
        server.resume_live(token, (4, (('a', 10, 0, True), ('b', 21, 10, True))))
    assert replaced.value.status == 409


def test_reconnected_occurrence_rejects_old_skip_command():
    from newsrs.sandbox_hls_bridge import HlsServer
    import threading
    server = HlsServer.__new__(HlsServer)
    server.live_lock = threading.Lock()
    server.stopping = threading.Event()
    server.live_done = threading.Event()
    server.live_session = None
    server.live_playback_id = None
    server.live_skip_pending = False
    token = server.begin_live()
    server.update_live(token, 'sending', 'same-entry')
    old = server.control_snapshot()['playback_id']
    server.end_live(token)
    token = server.begin_live()
    server.update_live(token, 'sending', 'same-entry')
    new = server.control_snapshot()['playback_id']
    assert new != old
    assert server.request_skip(old) == {'state': 'changed'}
    assert server.request_skip(new) == {'state': 'accepted'}


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize('coordinate', [False, True])
def test_live_playlist_reorder_remove_and_add_without_replaying(prepared, tmp_path, pcm_encoder, coordinate):
    path, entry, _, first, client, env = prepared
    tracks, ids = make_live_sequence(tmp_path, client, first, entry)
    process, port = start_hls(path, env, pcm_encoder, coordinate=coordinate)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\1\0\1\0' * 100
        assert client.put('/api/v1/playlist/order', json={'entry_ids':[ids[2], ids[0], ids[1]],'expected_revision':5}).status_code == 200
        assert client.post(f'/api/v1/playlist/entries/{ids[1]}/remove',json={'expected_revision':6}).status_code == 200
        assert client.post('/api/v1/playlist/entries',json={'artifact_id':tracks[3],'expected_revision':7}).status_code == 201
        assert response.read(4 * 192000 - 400) == b'\1\0\1\0' * (4 * 48000 - 100)
        assert response.read(192000) == b'\3\0\3\0' * 48000
        assert response.read(192000) == b'\4\0\4\0' * 48000
        assert response.read(19200) == bytes(19200)
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1])['phase'] == 'waiting'
        if coordinate:
            assert client.get('/api/v1/playback/lease/current').json() == {'reported': None}
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize('coordinate', [False, True])
def test_removing_current_track_advances_without_closing_stream(prepared, tmp_path, pcm_encoder, coordinate):
    path, entry, _, first, client, env = prepared
    _, ids = make_live_sequence(tmp_path, client, first, entry)
    process, port = start_hls(path, env, pcm_encoder, coordinate=coordinate)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\1\0\1\0' * 100
        assert client.post(f'/api/v1/playlist/entries/{ids[0]}/remove',json={'expected_revision':5}).status_code == 200
        preceding = 0
        while preceding < 4 * 192000:
            block = response.read(400)
            if block == b'\2\0\2\0' * 100:
                break
            assert block == b'\1\0\1\0' * 100
            preceding += len(block)
        else:
            pytest.fail('removed current track did not advance')
        assert response.read(192000 - 400) == b'\2\0\2\0' * (48000 - 100)
        assert response.read(192000) == b'\3\0\3\0' * 48000
        assert response.read(19200) == bytes(19200)
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1])['phase'] == 'waiting'
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_removing_all_tracks_waits_and_new_track_resumes(prepared, tmp_path, pcm_encoder):
    path, entry, _, first, client, env = prepared
    tracks, ids = make_live_sequence(tmp_path, client, first, entry)
    process, port = start_hls(path, env, pcm_encoder, coordinate=True)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\1\0\1\0' * 100
        for revision, identifier in enumerate(ids, 5):
            assert client.post(f'/api/v1/playlist/entries/{identifier}/remove', json={'expected_revision': revision}).status_code == 200
        previous = 0
        while previous < 4 * 192000:
            block = response.read(400)
            if block == bytes(400): break
            assert block == b'\1\0\1\0' * 100
            previous += len(block)
        else: pytest.fail('stream did not enter silent wait')
        assert client.post('/api/v1/playlist/entries', json={'artifact_id': tracks[3], 'expected_revision': 8}).status_code == 201
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            block = response.read(400)
            if block == b'\4\0\4\0' * 100: break
            assert block == bytes(400)
        else: pytest.fail('new track did not resume the same stream')
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1])['phase'] == 'sending'
    finally:
        if connection is not None: connection.close()
        stop_process(process)


def test_live_snapshot_rejects_rollback_or_changed_identity():
    from newsrs.sandbox_hls_bridge import live_playlist_compatible
    a = ('a', 10, 0, True); b = ('b', 20, 10, True)
    assert live_playlist_compatible(3, (a, b), (4, (('b', 20, 0, True), ('a', 10, 20, True))))
    assert live_playlist_compatible(3, (a, b), (4, (b,)))
    assert live_playlist_compatible(3, (a, b), (3, (('a', 10, 0, False), b)))
    assert not live_playlist_compatible(3, (a, b), (2, (a, b)))
    assert not live_playlist_compatible(3, (a, b), (3, (b, a)))
    assert not live_playlist_compatible(3, (a, b), (4, (('a', 11, 0, True), b)))


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_live_stream_waits_in_silence_and_plays_newly_approved_track(prepared, tmp_path, pcm_encoder):
    path, _, _, track, client, env = prepared
    enable_auto(client)
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        assert bridge_request(port, 'GET', '/live/audio.ts', {'Origin':'http://evil.invalid'})[0] == 403
        assert bridge_request(port, 'HEAD', '/live/audio.ts')[0] == 405
        assert bridge_request(port, 'GET', '/live/status', {'Origin':'http://evil.invalid'})[0] == 403
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1]) == {'phase':'idle','entry_id':None,'skipped':0,'last_skipped_entry_id':None}
        connection, response = open_live(port)
        assert response.status == 200 and response.getheader('content-type') == 'video/mp2t'
        assert response.read(400) == b'\1\0\1\0' * 100
        assert response.read(19200) == bytes(19200)
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1]) == {'phase':'waiting','entry_id':None,'skipped':0,'last_skipped_entry_id':None}
        second, second_response = open_live(port)
        try:
            assert second_response.status == 503
        finally:
            second.close()
        append_approved(tmp_path, client, track, 'live-append')
        deadline = time.monotonic() + 5
        found = False
        while time.monotonic() < deadline:
            if b'\1\0\1\0' * 100 in response.read(400):
                found = True
                break
        assert found, 'new approved track was not emitted after the silent gap'
        response.close(); connection.close(); connection = None
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            candidate, restarted = open_live(port)
            if restarted.status == 200:
                connection = candidate
                break
            assert restarted.status == 503
            candidate.close(); time.sleep(.1)
        else:
            pytest.fail('live stream slot remained occupied after disconnect')
        # Both very short occurrences have already completed; reconnecting
        # waits for new entries instead of replaying the first one.
        assert restarted.read(400) == bytes(400)
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize('failure', ['rejected', 'changed_file'])
def test_live_stream_ends_when_played_track_becomes_invalid(prepared, tmp_path, pcm_encoder, failure):
    path, entry, _, first, client, env = prepared
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, first).lyric_revision_id
        queue = JobQueue(engine)
        job, _ = queue.enqueue('long-live-revocation', JobSpec(lyric_id, 'yue2', 'model', 10, 42))
        lease = queue.claim()
        wav_path = tmp_path / 'music-artifacts' / f'{job.id}.wav'
        with wave.open(str(wav_path), 'wb') as wav:
            wav.setnchannels(2); wav.setsampwidth(2); wav.setframerate(48000)
            wav.writeframes(b'\1\0\1\0' * (48000 * 5))
        raw = wav_path.read_bytes()
        queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                              {'bytes':len(raw), 'frames':48000 * 5, 'sample_rate':48000, 'channels':2, 'sample_width':2})
        assert client.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
        assert client.post(f'/api/v1/playlist/entries/{entry}/remove', json={'expected_revision':1}).status_code == 200
        added = client.post('/api/v1/playlist/entries', json={'artifact_id':job.id,'expected_revision':2})
        assert added.status_code == 201
        active_entry = added.json()['entries'][0]['id']
    finally:
        engine.dispose()
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\1\0\1\0' * 100
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1]) == {'phase':'sending','entry_id':active_entry,'skipped':0,'last_skipped_entry_id':None}
        if failure == 'rejected':
            assert client.post(f'/api/v1/tracks/{job.id}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
        else:
            with wav_path.open('r+b') as output:
                output.seek(-1, 2); output.write(b'\xff')
        # The writer closes after the next check; audio already sent cannot be revoked.
        assert len(response.read()) < 400000
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1]) == {'phase':'failed','entry_id':None,'skipped':0,'last_skipped_entry_id':None}
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_live_stream_can_start_empty_and_wait_for_a_track(prepared, tmp_path, pcm_encoder):
    path, entry, _, track, client, env = prepared
    enable_auto(client)
    assert client.post(f'/api/v1/playlist/entries/{entry}/remove', json={'expected_revision':1}).status_code == 200
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(19200) == bytes(19200)
        append_approved(tmp_path, client, track, 'live-empty-append')
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if b'\1\0\1\0' * 100 in response.read(400):
                break
        else:
            pytest.fail('new track did not follow initial silence')
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_live_stream_observes_repeat_changes_while_waiting_and_playing(prepared, pcm_encoder):
    path, _, _, _, client, env = prepared
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\1\0\1\0' * 100
        assert response.read(19200) == bytes(19200)
        enabled = client.put('/api/v1/playlist/rules', json={'repeat':True, 'skip_invalid':False, 'expected_revision':0})
        assert enabled.status_code == 200
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if response.read(400) == b'\1\0\1\0' * 100:
                break
        else:
            pytest.fail('repeat did not resume the finished playlist')
        disabled = client.put('/api/v1/playlist/rules', json={'repeat':False, 'skip_invalid':False, 'expected_revision':1})
        assert disabled.status_code == 200
        deadline = time.monotonic() + 5
        silence = 0
        while time.monotonic() < deadline and silence < 19200:
            block = response.read(400)
            silence = silence + len(block) if not any(block) else 0
        assert silence >= 19200, 'repeat did not stop at a track boundary'
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_repeat_plays_a_new_tail_before_wrapping_and_stops_at_end_when_disabled(prepared, tmp_path, pcm_encoder):
    path, entry, _, first, client, env = prepared
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, first).lyric_revision_id
        queue = JobQueue(engine)
        one = constant_track(tmp_path, queue, lyric_id, 'repeat-first', 1)
        two = constant_track(tmp_path, queue, lyric_id, 'repeat-tail', 2)
        assert client.post(f'/api/v1/playlist/entries/{entry}/remove',json={'expected_revision':1}).status_code == 200
        assert client.post(f'/api/v1/tracks/{one}/decisions',json={'decision':'approved','expected_sequence':0}).status_code == 201
        assert client.post('/api/v1/playlist/entries',json={'artifact_id':one,'expected_revision':2}).status_code == 201
        assert client.put('/api/v1/playlist/rules',json={'repeat':True,'skip_invalid':False,'auto_add_approved':True,'expected_revision':0}).status_code == 200
    finally:
        engine.dispose()
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\1\0\1\0' * 100
        approved=client.post(f'/api/v1/tracks/{two}/decisions',json={'decision':'approved','expected_sequence':0})
        assert approved.status_code == 201 and approved.json()['playlist_result'] == 'added'
        assert response.read(192000 - 400) == b'\1\0\1\0' * (48000 - 100)
        assert response.read(192000) == b'\2\0\2\0' * 48000
        assert response.read(400) == b'\1\0\1\0' * 100
        assert client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':False,'auto_add_approved':True,'expected_revision':1}).status_code == 200
        assert response.read(192000 - 400) == b'\1\0\1\0' * (48000 - 100)
        assert response.read(192000) == b'\2\0\2\0' * 48000
        assert response.read(19200) == bytes(19200)
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_skip_invalid_starts_with_valid_tail_and_disabling_it_stops_stream(prepared, tmp_path, pcm_encoder):
    path, first_entry, _, first, client, env = prepared
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, first).lyric_revision_id
        second = constant_track(tmp_path, JobQueue(engine), lyric_id, 'skip-tail', 2)
        assert client.post(f'/api/v1/tracks/{second}/decisions',json={'decision':'approved','expected_sequence':0}).status_code == 201
        added = client.post('/api/v1/playlist/entries',json={'artifact_id':second,'expected_revision':1})
        assert added.status_code == 201
        tail_id = added.json()['entries'][-1]['id']
        assert client.post(f'/api/v1/tracks/{first}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
        assert client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':True,'expected_revision':0}).status_code == 200
    finally:
        engine.dispose()
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\2\0\2\0' * 100
        status = json.loads(bridge_request(port, 'GET', '/live/status')[1])
        assert status == {'phase':'sending','entry_id':tail_id,'skipped':1,'last_skipped_entry_id':first_entry}
        assert client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':False,'expected_revision':1}).status_code == 200
        assert len(response.read()) < 400000
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1]) == {'phase':'failed','entry_id':None,'skipped':1,'last_skipped_entry_id':first_entry}
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_repaired_skipped_entry_plays_after_completed_track_without_repeat(prepared, tmp_path, pcm_encoder):
    path, first_entry, _, first, client, env = prepared
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, first).lyric_revision_id
        second = constant_track(tmp_path, JobQueue(engine), lyric_id, 'valid-tail', 2)
        assert client.post(f'/api/v1/tracks/{second}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
        assert client.post('/api/v1/playlist/entries', json={'artifact_id':second,'expected_revision':1}).status_code == 201
        assert client.post(f'/api/v1/tracks/{first}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
        assert client.put('/api/v1/playlist/rules', json={'repeat':False,'skip_invalid':True,'expected_revision':0}).status_code == 200
    finally:
        engine.dispose()
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200
        assert response.read(192000) == b'\2\0\2\0' * 48000
        assert response.read(19200) == bytes(19200)
        assert client.post(f'/api/v1/tracks/{first}/decisions', json={'decision':'approved','expected_sequence':2}).status_code == 201
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            chunk = response.read(400)
            assert chunk != b'\2\0\2\0' * 100, 'completed track replayed'
            if chunk == b'\1\0\1\0' * 100:
                break
        else:
            pytest.fail('repaired skipped entry was not played')
        status = json.loads(bridge_request(port, 'GET', '/live/status')[1])
        assert status['skipped'] == 1 and status['last_skipped_entry_id'] == first_entry
        # The restored fixture is only 100 frames and can already have ended
        # by the time its status is queried.
        assert response.read(19200) == bytes(19200)
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_skip_corrupt_file_plays_following_track_without_sending_bad_audio(prepared, tmp_path, pcm_encoder):
    path, _, _, first, client, env = prepared
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, first).lyric_revision_id
        queue = JobQueue(engine)
        bad = constant_track(tmp_path, queue, lyric_id, 'skip-corrupt', 2)
        good = constant_track(tmp_path, queue, lyric_id, 'skip-good', 3)
        for index, track in enumerate((bad, good), 1):
            assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code == 201
            assert client.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':index}).status_code == 201
        with (tmp_path / 'music-artifacts' / f'{bad}.wav').open('r+b') as output:
            output.seek(-1, 2); output.write(b'\xff')
        assert client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':True,'expected_revision':0}).status_code == 200
    finally:
        engine.dispose()
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\1\0\1\0' * 100
        assert response.read(400) == b'\3\0\3\0' * 100
        status=json.loads(bridge_request(port, 'GET', '/live/status')[1])
        assert status['phase']=='sending' and status['skipped']==1
        playlist=client.get('/api/v1/playlist').json()
        ids=[item['id'] for item in playlist['entries']]
        assert client.put('/api/v1/playlist/order',json={'entry_ids':ids[::-1],'expected_revision':playlist['revision']}).status_code == 200
        assert response.read(192000 - 400) == b'\3\0\3\0' * (48000 - 100)
        assert response.read(19200) == bytes(19200)
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1])['phase']=='waiting'
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_invalid_playlist_is_rejected_before_stream_when_skipping_is_disabled(prepared, pcm_encoder):
    path, _, _, track, client, env = prepared
    assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
    process, port = start_hls(path, env, pcm_encoder)
    try:
        assert bridge_request(port, 'GET', '/live/audio.ts')[0] == 409
        assert json.loads(bridge_request(port, 'GET', '/live/status')[1]) == {'phase':'failed','entry_id':None,'skipped':0,'last_skipped_entry_id':None}
    finally:
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize('failure', ['rejected', 'changed_file'])
@pytest.mark.parametrize('coordinate', [False, True])
def test_invalid_current_track_skips_remainder_and_plays_next(prepared, tmp_path, pcm_encoder, failure, coordinate):
    path, entry, _, initial, client, env = prepared
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, initial).lyric_revision_id
        queue = JobQueue(engine)
        first = constant_track(tmp_path, queue, lyric_id, 'revoke-current', 1, seconds=4)
        second = constant_track(tmp_path, queue, lyric_id, 'after-current', 2)
        assert client.post(f'/api/v1/playlist/entries/{entry}/remove',json={'expected_revision':1}).status_code == 200
        for index, track in enumerate((first, second), 2):
            assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code == 201
            added=client.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':index})
            assert added.status_code == 201
            if track == second: next_entry=added.json()['entries'][-1]['id']
        assert client.put('/api/v1/playlist/rules',json={'repeat':False,'skip_invalid':True,'expected_revision':0}).status_code == 200
    finally:
        engine.dispose()
    process, port = start_hls(path, env, pcm_encoder, coordinate=coordinate)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(400) == b'\1\0\1\0' * 100
        if failure == 'rejected':
            assert client.post(f'/api/v1/tracks/{first}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
        else:
            with (tmp_path/'music-artifacts'/f'{first}.wav').open('r+b') as output:
                output.seek(-1, 2); output.write(b'\xff')
        preceding = 0
        while preceding < 400000:
            block=response.read(400)
            if block == b'\2\0\2\0' * 100:
                break
            assert block == b'\1\0\1\0' * 100
            preceding += len(block)
        else:
            pytest.fail('next approved track did not start after the current track became invalid')
        status=json.loads(bridge_request(port, 'GET', '/live/status')[1])
        assert status['phase']=='sending' and status['skipped']==1
        if coordinate:
            assert client.get('/api/v1/playback/lease/current').json()['reported']['entry_id']==next_entry
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize('repeat', [False, True])
def test_all_invalid_waits_in_silence_then_plays_restored_track(prepared, pcm_encoder, repeat):
    path, entry, _, track, client, env = prepared
    assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'rejected','expected_sequence':1}).status_code == 201
    assert client.put('/api/v1/playlist/rules',json={'repeat':repeat,'skip_invalid':True,'expected_revision':0}).status_code == 200
    process, port = start_hls(path, env, pcm_encoder)
    connection = None
    try:
        connection, response = open_live(port)
        assert response.status == 200 and response.read(19200) == bytes(19200)
        status=json.loads(bridge_request(port, 'GET', '/live/status')[1])
        assert status == {'phase':'waiting_invalid','entry_id':None,'skipped':1,'last_skipped_entry_id':entry}
        assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':2}).status_code == 201
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            if response.read(400)==b'\1\0\1\0'*100:
                break
        else:
            pytest.fail('restored track was not resumed')
    finally:
        if connection is not None: connection.close()
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_coordinated_live_reports_track_and_excludes_browser_until_disconnect(prepared, tmp_path, pcm_encoder):
    from test_agent_audio_api import AUDIO_TOKEN, PLAYBACK_TOKEN, PLAYLIST_TOKEN
    path, entry, _, first, client, env = prepared
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id=session.get(GenerationJob,first).lyric_revision_id
        track=constant_track(tmp_path,JobQueue(engine),lyric_id,'coordinated-live',2,seconds=2)
        assert client.post(f'/api/v1/playlist/entries/{entry}/remove',json={'expected_revision':1}).status_code==200
        assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
        result=client.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':2})
        assert result.status_code==201
        playing_entry=result.json()['entries'][0]['id']
    finally:
        engine.dispose()
    browser=client.post('/api/v1/playback/lease/acquire').json()['token']
    process, port=start_hls(path,env,pcm_encoder,coordinate=True)
    connection=None
    try:
        connection, response=open_live(port)
        assert response.status==409
        connection.close(); connection=None
        assert json.loads(bridge_request(port,'GET','/live/status')[1])['phase']=='busy'
        assert client.post('/api/v1/playback/lease/release',json={'token':browser}).json()=={'released':True}
        connection, response=open_live(port)
        assert response.status==200 and response.read(400)==b'\2\0\2\0'*100
        report=client.get('/api/v1/playback/lease/current').json()['reported']
        assert report and report['entry_id']==playing_entry
        assert client.post('/api/v1/playback/lease/acquire').status_code==409
        # Once the track has ended, the live connection keeps the lease while
        # the title is cleared during the silent wait.
        response.read(2*192000-400)
        assert response.read(19200)==bytes(19200)
        assert client.get('/api/v1/playback/lease/current').json()=={'reported':None}
        assert client.post('/api/v1/playback/lease/acquire').status_code==409
        response.close(); connection.close(); connection=None
        deadline=time.monotonic()+6
        while time.monotonic()<deadline:
            if json.loads(bridge_request(port,'GET','/live/status')[1])['phase']=='idle': break
            time.sleep(.1)
        else: pytest.fail('playback lease was not released after disconnect')
        acquired=client.post('/api/v1/playback/lease/acquire')
        assert acquired.status_code==200
        assert client.post('/api/v1/playback/lease/release',json={'token':acquired.json()['token']}).json()=={'released':True}
    finally:
        if connection is not None: connection.close()
        stdout,stderr=stop_process(process)
        assert all(secret not in stdout+stderr for secret in (AUDIO_TOKEN,PLAYLIST_TOKEN,PLAYBACK_TOKEN,browser))


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_live_stops_after_losing_lease_without_releasing_new_owner(prepared, tmp_path, pcm_encoder):
    path, entry, _, first, client, env=prepared
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id=session.get(GenerationJob,first).lyric_revision_id
        track=constant_track(tmp_path,JobQueue(engine),lyric_id,'lease-takeover',2,seconds=8)
        assert client.post(f'/api/v1/playlist/entries/{entry}/remove',json={'expected_revision':1}).status_code==200
        assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
        assert client.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':2}).status_code==201
    finally:
        engine.dispose()
    process,port=start_hls(path,env,pcm_encoder,coordinate=True)
    connection=None
    try:
        connection,response=open_live(port)
        assert response.status==200 and response.read(400)==b'\2\0\2\0'*100
        # Only this disposable test database is changed to simulate expiry.
        with sqlite3.connect(tmp_path/'newsrs.sqlite3') as db:
            db.execute('UPDATE playlist_playback_lease SET expires_unix = 1 WHERE id = 1')
        replacement=client.post('/api/v1/playback/lease/acquire')
        assert replacement.status_code==200
        token=replacement.json()['token']
        assert len(response.read())<1200000
        assert json.loads(bridge_request(port,'GET','/live/status')[1])['phase']=='failed'
        assert client.post('/api/v1/playback/lease/acquire').status_code==409
        assert client.post('/api/v1/playback/lease/release',json={'token':token}).json()=={'released':True}
    finally:
        if connection is not None: connection.close()
        stop_process(process)
