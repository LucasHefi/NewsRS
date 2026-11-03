"""Local HLS bridge contracts with a real scoped Unix agent and synthetic audio."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from test_agent_audio_api import AUDIO_TOKEN, OTHER_TOKEN, PLAYLIST_TOKEN, PLAYBACK_TOKEN
from test_sandbox_audio_bridge import bridge_request, prepared, start_process, stop_process
from test_playlist import make_track
from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue, JobSpec
from newsrs.models import GenerationJob
from sqlalchemy.orm import Session

HLS = Path(__file__).resolve().parents[1] / 'newsrs/sandbox_hls_bridge.py'


def test_manifest_cache_is_bounded_and_conflicting_revision_fails_closed():
    from collections import OrderedDict
    from newsrs.sandbox_hls_bridge import BridgeError, HlsServer, MAX_SNAPSHOTS

    server = object.__new__(HlsServer)
    server.snapshot_lock = threading.Lock()
    server.manifests = OrderedDict()
    for revision in range(MAX_SNAPSHOTS + 1):
        server.remember(revision, ((str(revision), 100, 0),))
    assert server.issued(0) is None
    assert server.issued(MAX_SNAPSHOTS) == ((str(MAX_SNAPSHOTS), 100, 0),)
    with pytest.raises(BridgeError) as error:
        server.remember(MAX_SNAPSHOTS, (('different', 100, 0),))
    assert error.value.status == 409


@pytest.fixture
def encoder(tmp_path):
    path = tmp_path / 'ffmpeg'
    path.write_text('#!/usr/bin/python3\nimport sys\nsys.stdin.buffer.read()\nsys.stdout.buffer.write(b"synthetic-transport-stream")\n')
    path.chmod(0o700)
    return path


def start_hls(path, env, encoder, tokens=(AUDIO_TOKEN, PLAYLIST_TOKEN), coordinate=False):
    command = [sys.executable, '-I', '-S', str(HLS), '--socket', str(path), '--ffmpeg', str(encoder), '--allow-local-clients']
    if coordinate:
        command.append('--coordinate-playback'); tokens=(*tokens, PLAYBACK_TOKEN)
    process, line = start_process(command, env, '\n'.join(tokens) + '\n')
    info = json.loads(line)
    assert info['scope'] == 'approved-playlist-hls'
    return process, int(info['url'].split(':')[2].split('/')[0])


def append_approved(tmp_path, ordinary, source_track, name):
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            lyric_id = session.get(GenerationJob, source_track).lyric_revision_id
        track = make_track(tmp_path, JobQueue(engine), JobSpec(lyric_id, 'yue2', 'model', 10, 42), name)
        result = ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0})
        assert result.status_code == 201 and result.json()['playlist_result'] == 'added'
        return track
    finally:
        engine.dispose()


def enable_auto(ordinary):
    result = ordinary.put('/api/v1/playlist/rules', json={'repeat': False, 'skip_invalid': False,
        'auto_add_approved': True, 'expected_revision': 0})
    assert result.status_code == 200


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_issued_segments_survive_append_but_not_remove_and_restore(prepared, tmp_path, encoder):
    path, entry, _, track, ordinary, env = prepared
    enable_auto(ordinary)
    process, port = start_hls(path, env, encoder)
    try:
        status, manifest, _ = bridge_request(port, 'GET', '/hls/index.m3u8')
        assert status == 200
        first_url = next(line for line in manifest.decode().splitlines() if line.startswith('/hls/'))
        assert first_url == f'/hls/1/0/{entry}.ts'
        append_approved(tmp_path, ordinary, track, 'hls-append')
        assert bridge_request(port, 'GET', first_url)[0] == 200
        status, updated, _ = bridge_request(port, 'GET', '/hls/index.m3u8')
        urls = [line for line in updated.decode().splitlines() if line.startswith('/hls/')]
        assert status == 200 and len(urls) == 2 and urls[0] == f'/hls/2/0/{entry}.ts'
        assert all(bridge_request(port, 'GET', target)[0] == 200 for target in urls)
        entries = ordinary.get('/api/v1/playlist').json()['entries']
        ids = [item['id'] for item in entries]
        assert ordinary.put('/api/v1/playlist/order', json={'expected_revision': 2, 'entry_ids': ids[::-1]}).status_code == 200
        assert ordinary.put('/api/v1/playlist/order', json={'expected_revision': 3, 'entry_ids': ids}).status_code == 200
        # Restoring the same order cannot make an old snapshot valid again.
        assert bridge_request(port, 'GET', first_url)[0] == 409
        assert bridge_request(port, 'GET', urls[0])[0] == 409
        assert bridge_request(port, 'GET', '/hls/index.m3u8')[0] == 200
        assert ordinary.post(f"/api/v1/playlist/entries/{entries[-1]['id']}/remove", json={'expected_revision': 4}).status_code == 200
        assert bridge_request(port, 'GET', first_url)[0] == 409
    finally:
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_append_during_encoding_preserves_inflight_segment(prepared, tmp_path):
    path, entry, _, track, ordinary, env = prepared
    enable_auto(ordinary)
    started, proceed = tmp_path / 'started-append', tmp_path / 'proceed-append'
    encoder = tmp_path / 'slow-append-ffmpeg'
    encoder.write_text('#!/usr/bin/python3\nimport sys,time\nfrom pathlib import Path\nsys.stdin.buffer.read()\n'
                       f'Path({str(started)!r}).touch()\n'
                       f'while not Path({str(proceed)!r}).exists(): time.sleep(.02)\n'
                       'sys.stdout.buffer.write(b"synthetic-transport-stream")\n')
    encoder.chmod(0o700)
    process, port = start_hls(path, env, encoder)
    result = []; thread = None
    try:
        assert bridge_request(port, 'GET', '/hls/index.m3u8')[0] == 200
        thread = threading.Thread(target=lambda: result.append(bridge_request(port, 'GET', f'/hls/1/0/{entry}.ts')), daemon=True)
        thread.start()
        for _ in range(250):
            if started.exists(): break
            time.sleep(.02)
        assert started.exists()
        append_approved(tmp_path, ordinary, track, 'hls-during-encode')
        proceed.touch(); thread.join(10)
        assert not thread.is_alive() and result[0][:2] == (200, b'synthetic-transport-stream')
    finally:
        proceed.touch()
        if thread is not None: thread.join(10)
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_hls_snapshot_segment_and_revocation(prepared, encoder):
    path, entry, expected, track, ordinary, env = prepared
    process, port = start_hls(path, env, encoder)
    try:
        status, manifest, headers = bridge_request(port, 'GET', '/hls/index.m3u8')
        assert status == 200 and headers['content-type'] == 'application/vnd.apple.mpegurl'
        lines = manifest.decode().splitlines()
        target = next(line for line in lines if line.startswith('/hls/'))
        assert target == f'/hls/1/0/{entry}.ts'
        assert '#EXT-X-ENDLIST' in lines and '#EXT-X-TARGETDURATION:1' in lines
        status, body, headers = bridge_request(port, 'GET', target)
        assert status == 200 and body == b'synthetic-transport-stream' and headers['content-type'] == 'video/mp2t'
        assert bridge_request(port, 'GET', f'/api/v1/playlist/entries/{entry}/audio')[1] == expected
        for bad, headers, code in [(target, {'Origin':'http://evil.invalid'}, 403),
                                   (target, {'Host':'evil.invalid'}, 403),
                                   (target, {'Authorization':'Bearer '+OTHER_TOKEN}, 403),
                                   (target+'?x=1', {}, 404),
                                   (f'/hls/9/0/{entry}.ts', {}, 409)]:
            assert bridge_request(port, 'GET', bad, headers)[0] == code
        assert bridge_request(port, 'HEAD', target)[0] == 405
        assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
        assert bridge_request(port, 'GET', target)[0] == 409
        assert bridge_request(port, 'GET', '/hls/index.m3u8')[0] == 409
    finally:
        stdout, stderr = stop_process(process)
    assert all(token not in stdout + stderr for token in (AUDIO_TOKEN, PLAYLIST_TOKEN, OTHER_TOKEN))


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_hls_rejects_changed_playlist_and_wrong_token(prepared, encoder):
    path, entry, _, _, ordinary, env = prepared
    process, port = start_hls(path, env, encoder)
    try:
        target = f'/hls/1/0/{entry}.ts'
        assert ordinary.post(f'/api/v1/playlist/entries/{entry}/remove', json={'expected_revision':1}).status_code == 200
        assert bridge_request(port, 'GET', target)[0] == 409
    finally:
        stop_process(process)
    process, port = start_hls(path, env, encoder, (AUDIO_TOKEN, OTHER_TOKEN))
    try:
        assert bridge_request(port, 'GET', '/hls/index.m3u8')[0] == 502
    finally:
        stop_process(process)


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
def test_hls_requires_distinct_tokens_and_explicit_local_access(prepared, encoder):
    path, _, _, _, _, env = prepared
    command = [sys.executable, '-I', '-S', str(HLS), '--socket', str(path), '--ffmpeg', str(encoder)]
    for args, data in [(command, AUDIO_TOKEN+'\n'+PLAYLIST_TOKEN+'\n'),
                       (command+['--allow-local-clients'], AUDIO_TOKEN+'\n'+AUDIO_TOKEN+'\n')]:
        result = subprocess.run(args, input=data, text=True, capture_output=True, env=env, timeout=5)
        assert result.returncode == 2 and AUDIO_TOKEN not in result.stderr and PLAYLIST_TOKEN not in result.stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Unix bridge is Linux-only')
@pytest.mark.parametrize('change', ['revoke', 'remove'])
def test_playlist_change_during_encoding_is_checked_before_delivery(prepared, tmp_path, change):
    path, entry, _, track, ordinary, env = prepared
    started = tmp_path / 'started'; proceed = tmp_path / 'proceed'; encoder = tmp_path / 'slow-ffmpeg'
    encoder.write_text('#!/usr/bin/python3\nimport sys,time\nfrom pathlib import Path\nsys.stdin.buffer.read()\n'
                       f'Path({str(started)!r}).touch()\n'
                       f'while not Path({str(proceed)!r}).exists(): time.sleep(.02)\n'
                       'sys.stdout.buffer.write(b"synthetic-transport-stream")\n')
    encoder.chmod(0o700)
    process, port = start_hls(path, env, encoder)
    result = []
    thread = threading.Thread(target=lambda: result.append(bridge_request(port, 'GET', f'/hls/1/0/{entry}.ts')), daemon=True)
    try:
        thread.start()
        for _ in range(250):
            if started.exists(): break
            time.sleep(.02)
        assert started.exists()
        if change == 'revoke':
            assert ordinary.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
        else:
            assert ordinary.post(f'/api/v1/playlist/entries/{entry}/remove', json={'expected_revision':1}).status_code == 200
        proceed.touch(); thread.join(10)
        assert not thread.is_alive() and result[0][:2] == (409, b'')
    finally:
        proceed.touch(); thread.join(10); stop_process(process)
