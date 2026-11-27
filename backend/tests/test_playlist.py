import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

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


def test_playlist_envelope_requires_current_approval_and_checked_audio(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        artifact = make_track(tmp_path, queue, spec, 'envelope')
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        entry = client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': 0}).json()['entries'][0]['id']
        url = f'/api/v1/playlist/entries/{entry}/envelope'
        result = client.get(url)
        assert result.status_code == 200
        assert result.headers['cache-control'] == 'private, no-store'
        assert result.json()['entry_id'] == entry
        assert len(result.json()['peaks']) == 256
        assert max(result.json()['peaks']) > 0
        audio = tmp_path / 'music-artifacts' / f'{artifact}.wav'
        raw = audio.read_bytes()
        audio.write_bytes(raw[:-1] + b'\2')
        assert client.get(url).status_code == 409
        audio.write_bytes(raw)
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
        assert client.get(url).status_code == 409
    finally:
        engine.dispose()


@pytest.mark.skipif(sys.platform == 'win32', reason='Persistent envelope cache is currently POSIX only')
def test_envelope_cache_after_backend_restart_still_requires_approval(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    script = '''
import json, sys
from fastapi.testclient import TestClient
import newsrs.audio_envelope as envelope
from newsrs.main import app
def forbidden(*args): raise RuntimeError('unexpected decode after backend restart')
envelope._decode = forbidden
with TestClient(app, base_url='http://127.0.0.1:18765', client=('127.0.0.1', 1234)) as client:
    response = client.get(sys.argv[1])
    print(json.dumps({'status': response.status_code, 'body': response.json()}))
'''

    def fresh_backend(path):
        result = subprocess.run([sys.executable, '-c', script, path], env=dict(os.environ),
                                capture_output=True, text=True, timeout=20, check=True)
        return json.loads(result.stdout)

    try:
        artifact = make_track(tmp_path, queue, spec, 'persistent-envelope')
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        entry = client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': 0}).json()['entries'][0]['id']
        path = f'/api/v1/playlist/entries/{entry}/envelope'
        initial = client.get(path)
        assert initial.status_code == 200
        result = fresh_backend(path)
        assert result['status'] == 200 and result['body'] == initial.json()
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
        assert fresh_backend(path)['status'] == 409
    finally:
        client.close()
        engine.dispose()


@pytest.mark.parametrize('change', ['approval', 'removed', 'replaced'])
def test_playlist_envelope_rechecks_after_slow_decode(tmp_path, monkeypatch, change):
    from newsrs import audio_envelope

    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    decoding, release = Event(), Event()
    original = audio_envelope.envelope

    def slow_envelope(*args):
        decoding.set()
        assert release.wait(10)
        return original(*args)

    monkeypatch.setattr(audio_envelope, 'envelope', slow_envelope)
    try:
        artifact = make_track(tmp_path, queue, spec, 'slow-envelope')
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        entry = client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': 0}).json()['entries'][0]['id']
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.get, f'/api/v1/playlist/entries/{entry}/envelope')
            assert decoding.wait(10)
            try:
                if change == 'approval':
                    assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
                elif change == 'removed':
                    assert client.post(f'/api/v1/playlist/entries/{entry}/remove', json={'expected_revision': 1}).status_code == 200
                else:
                    audio = tmp_path / 'music-artifacts' / f'{artifact}.wav'
                    replacement = audio.with_suffix('.replacement')
                    replacement.write_bytes(audio.read_bytes())
                    replacement.replace(audio)
            finally:
                release.set()
            assert future.result(timeout=10).status_code == 409
    finally:
        release.set()
        engine.dispose()


def test_local_decision_receipt_identifies_exact_committed_approval(tmp_path, monkeypatch):
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        a = make_track(tmp_path, queue, spec, 'tracked-decision')
        b = make_track(tmp_path, queue, spec, 'other-track')
        assert client.put('/api/v1/playlist/rules', json={
            'repeat': False, 'skip_invalid': False, 'auto_add_approved': True, 'expected_revision': 0,
        }).status_code == 200
        request_id = str(uuid4())
        receipt_path = f'/api/v1/tracks/{a}/decision-receipts/{request_id}'
        assert client.get(receipt_path).status_code == 404
        headers = {'X-NewsRS-Request-ID': request_id}
        approval = {'decision': 'approved', 'expected_sequence': 0}
        path = f'/api/v1/tracks/{a}/decisions'
        assert client.post(path, json=approval, headers={'X-NewsRS-Request-ID': 'invalid'}).status_code == 422
        response = client.post(path, json=approval, headers=headers)
        assert response.status_code == 201
        assert response.json()['playlist_result'] == 'added'
        assert client.post(path, json=approval, headers=headers).status_code == 409
        assert client.post(f'/api/v1/tracks/{b}/decisions', json=approval, headers=headers).status_code == 409
        assert client.get(f'/api/v1/tracks/{b}/decision-receipts/{request_id}').status_code == 404
        assert [entry['artifact_id'] for entry in client.get('/api/v1/playlist').json()['entries']] == [a]
        assert client.post(path, json={'decision': 'rejected', 'expected_sequence': 1}).status_code == 201
        with TestClient(app) as reopened:
            receipt = reopened.get(receipt_path)
            assert receipt.headers['cache-control'] == 'private, no-store'
            assert receipt.json() == {
                'request_id': request_id, 'artifact_id': a, 'sequence': 1, 'decision': 'approved',
                'created_at': response.json()['created_at'],
            }
        assert [item['sequence'] for item in client.get(path).json()] == [2, 1]
    finally:
        engine.dispose()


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


def test_large_playlist_uses_latest_decisions_and_shared_source_without_query_per_entry(tmp_path, monkeypatch):
    from uuid import uuid4
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session
    from newsrs.models import PlaylistEntry
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        identifiers = [make_track(tmp_path, queue, spec, f'large-playlist-{index}') for index in range(100)]
        first, missing = identifiers[:2]
        assert client.post(f'/api/v1/tracks/{first}/decisions', json={'decision':'approved', 'expected_sequence':0}).status_code == 201
        assert client.post(f'/api/v1/tracks/{first}/decisions', json={'decision':'rejected', 'expected_sequence':1}).status_code == 201
        assert client.post(f'/api/v1/tracks/{missing}/decisions', json={'decision':'approved', 'expected_sequence':0}).status_code == 201
        (tmp_path / 'music-artifacts' / f'{missing}.wav').unlink()
        with Session(engine) as session:
            session.add_all([PlaylistEntry(id=str(uuid4()), artifact_id=identifier, position=index) for index, identifier in enumerate(identifiers)])
            session.commit()
        queries = []
        def count_query(*args): queries.append(1)
        event.listen(Engine, 'before_cursor_execute', count_query)
        try: response = client.get('/api/v1/playlist')
        finally: event.remove(Engine, 'before_cursor_execute', count_query)
        assert response.status_code == 200
        entries = response.json()['entries']
        assert len(entries) == 100 and [entry['artifact_id'] for entry in entries] == identifiers
        assert not entries[0]['approved'] and entries[0]['file_present']
        assert entries[1]['approved'] and not entries[1]['file_present']
        assert all(entry['source_current'] and entry['lyric_current'] for entry in entries)
        assert len(queries) <= 30
    finally:
        client.close(); engine.dispose()


def test_playlist_keeps_distinct_lyric_validity_after_edit(tmp_path, monkeypatch):
    from dataclasses import replace
    from uuid import uuid4
    from sqlalchemy.orm import Session
    from newsrs.models import PlaylistEntry
    _, engine, queue, spec, client, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    try:
        created = client.post('/api/v1/lyrics', json={'article_id':article['id'], 'article_revision_id':article['current_revision_id'], 'title':'Další text', 'body':'Obsah'})
        assert created.status_code == 201
        lyric = created.json()
        approved = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id':lyric['current']['id']}).json()
        first = make_track(tmp_path, queue, spec, 'distinct-one')
        second = make_track(tmp_path, queue, replace(spec, lyric_revision_id=approved['current']['id']), 'distinct-two')
        with Session(engine) as session:
            session.add_all([PlaylistEntry(id=str(uuid4()), artifact_id=first, position=0), PlaylistEntry(id=str(uuid4()), artifact_id=second, position=1)])
            session.commit()
        changed = client.post(f"/api/v1/lyrics/{lyric['id']}/revisions", json={'expected_revision_id':approved['current']['id'], 'title':'Změněný text', 'body':'Obsah'})
        assert changed.status_code == 200
        entries = client.get('/api/v1/playlist').json()['entries']
        assert [entry['artifact_id'] for entry in entries] == [first, second]
        assert entries[0]['source_current'] and entries[0]['lyric_current']
        assert entries[1]['source_current'] and not entries[1]['lyric_current']
    finally:
        client.close(); engine.dispose()


def test_playlist_shared_sources_preserve_individual_selection_provenance(tmp_path, monkeypatch):
    from uuid import uuid4
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobQueue, JobSpec
    from newsrs.models import PlaylistEntry
    from test_lyrics import _manual_multi_fixture
    client, _, (primary, extra) = _manual_multi_fixture(tmp_path, monkeypatch)
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        def create(title, additional):
            payload={'article_id':primary['id'],'article_revision_id':primary['current_revision_id'],'title':title,'body':'Sloka'}
            if additional:payload['additional_sources']=[{'article_id':extra['id'],'article_revision_id':extra['current_revision_id']}]
            doc=client.post('/api/v1/lyrics',json=payload).json()
            return client.post(f"/api/v1/lyrics/{doc['id']}/approval",json={'expected_revision_id':doc['current']['id']}).json()['current']['id']
        plain=create('Bez dalšího zdroje',False)
        revoked=create('Starší výběr dalšího zdroje',True)
        queue=JobQueue(engine)
        identifiers=[make_track(tmp_path,queue,JobSpec(revision,'yue2','model',10,42),f'provenance-{i}') for i,revision in enumerate((plain,revoked))]
        assert client.post(f"/api/v1/articles/{extra['id']}/decision",json={'decision':'rejected'}).status_code==200
        assert client.post(f"/api/v1/articles/{extra['id']}/decision",json={'decision':'selected'}).status_code==200
        renewed=create('Nový výběr dalšího zdroje',True)
        identifiers.append(make_track(tmp_path,queue,JobSpec(renewed,'yue2','model',10,42),'provenance-2'))
        with Session(engine) as session:
            session.add_all([PlaylistEntry(id=str(uuid4()),artifact_id=identifier,position=index) for index,identifier in enumerate(identifiers)])
            session.commit()
        entries=client.get('/api/v1/playlist').json()['entries']
        assert [entry['source_current'] for entry in entries]==[True,False,True]
        assert all(entry['lyric_current'] for entry in entries)
    finally:
        client.close();engine.dispose()


def test_playlist_read_keeps_database_snapshot_during_concurrent_changes(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from threading import Event
    from newsrs import playlist
    _, engine, queue, spec, client, _, article, _, _ = fixture_queue(tmp_path, monkeypatch)
    entered, release = Event(), Event()
    try:
        created = client.post('/api/v1/lyrics', json={'article_id':article['id'], 'article_revision_id':article['current_revision_id'], 'title':'Druhý text', 'body':'Obsah'}).json()
        approved = client.post(f"/api/v1/lyrics/{created['id']}/approval", json={'expected_revision_id':created['current']['id']}).json()
        first = make_track(tmp_path, queue, spec, 'snapshot-first')
        second = make_track(tmp_path, queue, replace(spec, lyric_revision_id=approved['current']['id']), 'snapshot-second')
        for index, identifier in enumerate((first, second)):
            assert client.post(f'/api/v1/tracks/{identifier}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
            assert client.post('/api/v1/playlist/entries', json={'artifact_id':identifier,'expected_revision':index}).status_code == 201
        original = playlist._file_present
        def paused(artifact):
            if artifact.id == first and not entered.is_set():
                entered.set()
                if not release.wait(10): raise RuntimeError('Concurrent test timed out')
            return original(artifact)
        monkeypatch.setattr(playlist, '_file_present', paused)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.get, '/api/v1/playlist')
            assert entered.wait(10)
            assert client.post(f'/api/v1/tracks/{second}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
            response = client.post(f"/api/v1/lyrics/{created['id']}/revisions", json={'expected_revision_id':approved['current']['id'],'title':'Změněný text','body':'Obsah'})
            assert response.status_code == 200
            release.set()
            snapshot = future.result(timeout=10)
        assert snapshot.status_code == 200
        assert snapshot.json()['entries'][1]['approved'] and snapshot.json()['entries'][1]['lyric_current']
        latest = client.get('/api/v1/playlist').json()['entries'][1]
        assert not latest['approved'] and not latest['lyric_current']
    finally:
        release.set(); client.close(); engine.dispose()


def test_playlist_batches_keep_decisions_at_boundary(tmp_path, monkeypatch):
    from uuid import uuid4
    from sqlalchemy.orm import Session
    from newsrs.models import PlaylistEntry
    _, engine, queue, spec, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        ids = [make_track(tmp_path, queue, spec, f'batch-boundary-{index}') for index in range(402)]
        for index in (0, 399, 400, 401):
            assert client.post(f'/api/v1/tracks/{ids[index]}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
        assert client.post(f'/api/v1/tracks/{ids[400]}/decisions', json={'decision':'rejected','expected_sequence':1}).status_code == 201
        with Session(engine) as session:
            session.add_all([PlaylistEntry(id=str(uuid4()),artifact_id=identifier,position=index) for index,identifier in enumerate(ids)])
            session.commit()
        response = client.get('/api/v1/playlist')
        assert response.status_code == 200
        entries = response.json()['entries']
        assert len(entries) == 402 and [entry['artifact_id'] for entry in entries] == ids
        assert [entries[i]['approved'] for i in (0, 398, 399, 400, 401)] == [True, False, True, False, True]
        preview = client.get('/api/v1/playlist/preview', params={'after':entries[398]['id'],'limit':3}).json()
        assert [entry['approved'] for entry in preview['entries']] == [True, False, True]
    finally:
        client.close(); engine.dispose()


def test_playlist_lyric_matches_the_exact_approved_revision(tmp_path, monkeypatch):
    _, engine, queue, spec, client, _, _, _, lyric = fixture_queue(tmp_path, monkeypatch)
    try:
        artifact = make_track(tmp_path, queue, spec, 'lyric-display')
        assert client.post(f'/api/v1/tracks/{artifact}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        entry = client.post('/api/v1/playlist/entries', json={'artifact_id': artifact, 'expected_revision': 0}).json()['entries'][0]
        url = f"/api/v1/playlist/entries/{entry['id']}/lyric"
        result = client.get(url)
        assert result.status_code == 200 and result.headers['cache-control'] == 'private, no-store'
        assert result.json() == {'entry_id': entry['id'], 'artifact_id': artifact, 'revision_id': lyric['current']['id'], 'sequence': lyric['current']['sequence'], 'title': lyric['current']['title'], 'body': lyric['current']['body']}
        changed = client.post(f"/api/v1/lyrics/{lyric['id']}/revisions", json={'expected_revision_id': lyric['current']['id'], 'title': 'Nový text', 'body': 'Jiné znění'})
        assert changed.status_code == 200
        assert client.get(url).status_code == 409
        assert client.get('/api/v1/playlist/entries/not-an-id/lyric').status_code == 404
    finally:
        engine.dispose()
