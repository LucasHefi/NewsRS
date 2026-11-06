import hashlib
import json
import sqlite3
import sys
import wave
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from newsrs.job_queue import JobSpec
from newsrs.main import app
from newsrs.models import PlaylistEvent
from test_job_queue import fixture_queue
import pytest


def make_track(tmp_path, queue, spec, name):
    job, _ = queue.enqueue(name, JobSpec(spec.lyric_revision_id, "yue2", "model", 10, 42))
    lease = queue.claim()
    folder = tmp_path / "music-artifacts"; folder.mkdir(mode=0o700, exist_ok=True)
    audio = folder / f"{job.id}.wav"
    with wave.open(str(audio), "wb") as out:
        out.setnchannels(2); out.setsampwidth(2); out.setframerate(48000); out.writeframes(b"\1\0\1\0" * 100)
    raw = audio.read_bytes()
    queue.finish_artifact(job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                          {"bytes": len(raw), "frames": 100, "sample_rate": 48000, "channels": 2, "sample_width": 2})
    return job.id


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX permission and symlink semantics')
def test_playlist_and_library_mark_unsafe_artifact_directory_unavailable(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        artifact = make_track(tmp_path, queue, spec, 'unsafe-directory')
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision':'approved', 'expected_sequence':0}).status_code == 201
        assert client.post('/api/v1/playlist/entries', json={'artifact_id':artifact, 'expected_revision':0}).status_code == 201
        folder = tmp_path/'music-artifacts'
        def check(expected):
            assert client.get('/api/v1/playlist').json()['entries'][0]['file_present'] is expected
            assert client.get('/api/v1/playlist/preview').json()['entries'][0]['file_present'] is expected
            assert client.get('/api/v1/tracks').json()[0]['file_present'] is expected
        check(True)
        folder.chmod(0o755)
        try:
            check(False)
        finally:
            folder.chmod(0o700)
        moved = tmp_path/'actual-artifacts'; folder.rename(moved); folder.symlink_to(moved, target_is_directory=True)
        try:
            check(False)
        finally:
            folder.unlink(); moved.rename(folder)
        check(True)
    finally:
        engine.dispose()


def test_playlist_editing_provenance_and_restart(tmp_path, monkeypatch):
    _, engine, queue, spec, client, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    a, b = [make_track(tmp_path, queue, spec, name) for name in ("one", "two")]
    add = lambda artifact, revision: client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': revision})
    assert client.get('/api/v1/playlist').json() == {"revision": 0, "entries": []}
    assert add(a, 0).status_code == 409
    for artifact in (a, b):
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    audio_b = tmp_path / 'music-artifacts' / f'{b}.wav'
    raw_b = audio_b.read_bytes()
    audio_b.write_bytes(raw_b[:-1] + b'\2')
    assert add(b, 0).status_code == 409
    audio_b.write_bytes(raw_b)
    first = add(a, 0).json()
    assert first['revision'] == 1 and first['entries'][0]['artifact_id'] == a
    audio_url = f"/api/v1/playlist/entries/{first['entries'][0]['id']}/audio"
    audio = client.get(audio_url, headers={'Range': 'bytes=0-9'})
    assert audio.status_code == 206 and audio.content == (tmp_path / 'music-artifacts' / f'{a}.wav').read_bytes()[:10]
    audio_a = tmp_path / 'music-artifacts' / f'{a}.wav'
    raw_a = audio_a.read_bytes()
    audio_a.write_bytes(raw_a[:-1] + b'\2')
    assert client.get(audio_url).status_code == 409
    audio_a.write_bytes(raw_a)
    assert client.post(f'/api/v1/tracks/{a}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
    assert client.get(audio_url).status_code == 409
    assert client.post(f'/api/v1/tracks/{a}/decisions', json={'decision': 'approved', 'expected_sequence': 2}).status_code == 201
    assert add(a, 1).status_code == 409
    assert add(b, 0).status_code == 409
    second = add(b, 1).json()
    aid, bid = [item['id'] for item in second['entries']]
    assert client.get('/api/v1/playlist').headers['cache-control'] == 'private, no-store'
    preview_response = client.get('/api/v1/playlist/preview?limit=1')
    assert preview_response.headers['cache-control'] == 'private, no-store'
    preview = preview_response.json()
    assert preview['revision'] == 2 and preview['total'] == 2 and [e['artifact_id'] for e in preview['entries']] == [a]
    following = client.get(f'/api/v1/playlist/preview?limit=1&after={aid}').json()
    assert following['current_found'] and following['total'] == 1 and following['entries'][0]['id'] == bid
    assert client.get('/api/v1/playlist/preview?after=invalid').status_code == 422
    assert client.put('/api/v1/playlist/order', json={'entry_ids': [aid, aid], 'expected_revision': 2}).status_code == 409
    reordered = client.put('/api/v1/playlist/order', json={'entry_ids': [bid, aid], 'expected_revision': 2}).json()
    assert reordered['revision'] == 3 and [e['artifact_id'] for e in reordered['entries']] == [b, a]
    assert client.put('/api/v1/playlist/order', json={'entry_ids': [bid, aid], 'expected_revision': 3}).json()['revision'] == 3
    # Simulate a new application client reading the same persistent database.
    assert TestClient(app).get('/api/v1/playlist').json() == reordered
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Zmena</title></item></channel></rss>'
    client.post(f'/api/v1/feeds/{feed["id"]}/refresh')
    assert not client.get('/api/v1/playlist').json()['entries'][0]['source_current']
    assert client.get(audio_url).status_code == 409
    assert client.post(f'/api/v1/playlist/entries/{bid}/remove', json={'expected_revision': 2}).status_code == 409
    removed = client.post(f'/api/v1/playlist/entries/{bid}/remove', json={'expected_revision': 3}).json()
    assert removed['revision'] == 4 and [e['artifact_id'] for e in removed['entries']] == [a]
    assert add(b, 4).status_code == 409
    assert client.get(f'/api/v1/playlist/entries/{bid}/audio').status_code == 404
    assert client.get(f'/api/v1/playlist/preview?after={bid}').json()['current_found'] is False
    with Session(engine) as session:
        events = list(session.scalars(select(PlaylistEvent).order_by(PlaylistEvent.revision)))
        assert [event.action for event in events] == ['added', 'added', 'reordered', 'removed']
        assert json.loads(events[2].order_json) == [{'entry_id': bid, 'artifact_id': b}, {'entry_id': aid, 'artifact_id': a}]


def test_concurrent_playlist_adds_have_one_winner(tmp_path, monkeypatch):
    _, _, queue, spec, client, _, _, _, _ = fixture_queue(tmp_path, monkeypatch)
    ids = [make_track(tmp_path, queue, spec, name) for name in ('one', 'two')]
    for artifact in ids:
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda artifact: client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': 0}).status_code, ids))
    assert sorted(statuses) == [201, 409]
    assert len(client.get('/api/v1/playlist').json()['entries']) == 1


def test_local_m3u_uses_ordered_checked_audio_urls_and_revalidates(tmp_path, monkeypatch):
    _, engine, queue, spec, client, feed, _, xml, _ = fixture_queue(tmp_path, monkeypatch)
    local = TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234))
    remote = TestClient(app, base_url='http://127.0.0.1:18765', client=('192.0.2.1', 1234))
    assert remote.get('/api/v1/playlist/local.m3u').status_code == 403
    assert local.get('/api/v1/playlist/local.m3u').status_code == 409
    ids = [make_track(tmp_path, queue, spec, name) for name in ('one', 'two')]
    for index, artifact in enumerate(ids):
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        added = client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': index}).json()
    entry_ids = [entry['id'] for entry in added['entries']]
    result = local.get('/api/v1/playlist/local.m3u')
    assert result.status_code == 200 and result.headers['cache-control'] == 'no-store'
    assert result.text.splitlines() == ['#EXTM3U', '#EXTINF:1,NewsRS 1', f'http://127.0.0.1:18765/api/v1/playlist/entries/{entry_ids[0]}/audio',
                                         '#EXTINF:1,NewsRS 2', f'http://127.0.0.1:18765/api/v1/playlist/entries/{entry_ids[1]}/audio']
    assert 'example.org' not in result.text and 'Píseň' not in result.text
    audio_url = f'/api/v1/playlist/entries/{entry_ids[0]}/audio'
    full = local.get(audio_url)
    assert full.status_code == 200 and full.content == (tmp_path / 'music-artifacts' / f'{ids[0]}.wav').read_bytes()
    assert local.get(audio_url, headers={'Range': 'bytes=2-5'}).content == full.content[2:6]
    assert local.get(audio_url, headers={'Range': 'bytes=99999-'}).status_code == 416
    assert local.get('/api/v1/playlist/entries/..%2f..%2fetc%2fpasswd/audio').status_code in (404, 422)
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute('UPDATE playlist_entries SET id=? WHERE id=?', ('bad\nhttp://example.org/', entry_ids[0]))
    assert local.get('/api/v1/playlist/local.m3u').status_code == 409
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute('UPDATE playlist_entries SET id=? WHERE id=?', (entry_ids[0], 'bad\nhttp://example.org/'))
    assert local.get('/api/v1/playlist/local.m3u').status_code == 200
    assert client.post(f'/api/v1/tracks/{ids[0]}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
    assert local.get('/api/v1/playlist/local.m3u').status_code == 409
    assert local.get(audio_url).status_code == 409
    assert client.post(f'/api/v1/tracks/{ids[0]}/decisions', json={'decision': 'approved', 'expected_sequence': 2}).status_code == 201
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Changed</title></item></channel></rss>'
    client.post(f'/api/v1/feeds/{feed["id"]}/refresh')
    assert local.get('/api/v1/playlist/local.m3u').status_code == 409
    assert local.get(audio_url).status_code == 409
    engine.dispose()
