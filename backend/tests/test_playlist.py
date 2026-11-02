import hashlib
import json
import wave
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from newsrs.job_queue import JobSpec
from newsrs.main import app
from newsrs.models import PlaylistEvent
from test_job_queue import fixture_queue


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
    assert add(a, 1).status_code == 409
    assert add(b, 0).status_code == 409
    second = add(b, 1).json()
    aid, bid = [item['id'] for item in second['entries']]
    preview = client.get('/api/v1/playlist/preview?limit=1').json()
    assert preview['revision'] == 2 and preview['total'] == 2 and [e['artifact_id'] for e in preview['entries']] == [a]
    assert client.put('/api/v1/playlist/order', json={'entry_ids': [aid, aid], 'expected_revision': 2}).status_code == 409
    reordered = client.put('/api/v1/playlist/order', json={'entry_ids': [bid, aid], 'expected_revision': 2}).json()
    assert reordered['revision'] == 3 and [e['artifact_id'] for e in reordered['entries']] == [b, a]
    assert client.put('/api/v1/playlist/order', json={'entry_ids': [bid, aid], 'expected_revision': 3}).json()['revision'] == 3
    # Simulate a new application client reading the same persistent database.
    assert TestClient(app).get('/api/v1/playlist').json() == reordered
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Zmena</title></item></channel></rss>'
    client.post(f'/api/v1/feeds/{feed["id"]}/refresh')
    assert not client.get('/api/v1/playlist').json()['entries'][0]['source_current']
    assert client.post(f'/api/v1/playlist/entries/{bid}/remove', json={'expected_revision': 2}).status_code == 409
    removed = client.post(f'/api/v1/playlist/entries/{bid}/remove', json={'expected_revision': 3}).json()
    assert removed['revision'] == 4 and [e['artifact_id'] for e in removed['entries']] == [a]
    assert add(b, 4).status_code == 409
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
