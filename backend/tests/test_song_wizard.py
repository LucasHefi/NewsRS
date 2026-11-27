"""Exercise the production workflow with an isolated provider and locally generated PCM."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import hashlib
from types import SimpleNamespace
from uuid import uuid4
import wave

import pytest

from newsrs.db import create_sqlite_engine
from newsrs.job_queue import JobQueue
from newsrs.llm_contract import ProviderResult
from test_lyric_generation import setup_generation


@pytest.mark.parametrize('mode,auto_add', [('manual', False), ('direct', True), ('direct', False)])
def test_song_checkpoints_and_exactly_once_queue(setup_generation, monkeypatch, mode, auto_add):
    client, payload, database, article, prompt = setup_generation
    calls = []

    class Provider:
        async def generate(self, request):
            calls.append(request)
            return ProviderResult('Zkušební sloka', 'test-model')

    monkeypatch.setattr('newsrs.lyric_generation.make_provider', lambda _: Provider())
    monkeypatch.setenv('NEWSRS_MUSIC_WORKER_MODE', 'external')
    monkeypatch.setattr('newsrs.music_api.license_for_model', lambda *_: True)
    monkeypatch.setattr('newsrs.music_api.runtime_for_model', lambda model: SimpleNamespace(model_id=model))
    monkeypatch.setattr('newsrs.music_api.verified_runtime', lambda _: nullcontext())
    if auto_add:
        assert client.put('/api/v1/playlist/rules', json={'repeat': False, 'skip_invalid': False,
            'auto_add_approved': True, 'expected_revision': 0}).status_code == 200
    style = client.post('/api/v1/music/styles', json={'id':str(uuid4()), 'name':'Test', 'instruction':'ambient'}).json()
    preset = client.post('/api/v1/creation-sets', json={'id':str(uuid4()), 'name':'Test',
        'prompt_revision_id':prompt['current']['id'], 'style_revision_id':style['id']}).json()
    start = {key: payload[key] for key in ('article_id', 'article_revision_id', 'model', 'endpoint')}
    start.update(request_id=str(uuid4()), creation_set_revision_id=preset['id'])
    if mode == 'direct':
        start['mode'] = 'direct'
    path = '/api/v1/song-wizard'
    assert client.post(path, json={**start, 'endpoint':'https://example.org'}).status_code == 422
    assert client.post(path, json=start).json()['mode'] == mode
    assert client.post(path, json=start).json()['stage'] == 'lyrics'
    assert client.post(path, json={**start, 'duration_seconds':77}).status_code == 409
    run = path + '/' + start['request_id']

    def advance(**data):
        response = client.post(run + '/advance', json=data)
        assert response.status_code == 200, response.text
        value = response.json()
        assert value['error'] is None, value
        return value

    draft = advance()
    assert len(calls) == 1 and draft['stage'] == 'lyric_review'
    if mode == 'manual':
        assert advance()['stage'] == 'lyric_review'
        assert client.get('/api/v1/music/jobs').json() == []
        approved = advance(approve='lyrics', expected_revision_id=draft['lyric_revision_id'])
    else:
        approved = advance()
    reuse = {**start, 'request_id':str(uuid4()), 'lyric_document_id':draft['lyric_document_id'],
             'lyric_revision_id':draft['lyric_revision_id']}
    assert client.post(path, json=reuse).status_code == 409
    reuse['lyric_revision_id'] = approved['lyric_revision_id']
    assert client.post(path, json=reuse).json()['stage'] == 'music'
    assert len(calls) == 1
    running = advance()
    engine = create_sqlite_engine(database)
    try:
        queue = JobQueue(engine)
        lease = queue.claim()
        assert lease.job.id == running['job_id']
        folder = database.parent / 'music-artifacts'
        folder.mkdir(mode=0o700, exist_ok=True)
        audio = folder / (lease.job.id + '.wav')
        with wave.open(str(audio), 'wb') as stream:
            stream.setnchannels(2)
            stream.setsampwidth(2)
            stream.setframerate(48000)
            stream.writeframes(bytes(400))
        raw = audio.read_bytes()
        queue.finish_artifact(lease.job.id, lease.token, hashlib.sha256(raw).hexdigest(),
                              {'bytes':len(raw), 'frames':100, 'sample_rate':48000, 'channels':2, 'sample_width':2})
    finally:
        engine.dispose()
    review = advance()
    assert review['stage'] == 'music_review'
    if mode == 'manual':
        assert advance()['stage'] == 'music_review'
        assert client.get('/api/v1/playlist').json()['entries'] == []
        queued = advance(approve='music', expected_artifact_id=review['artifact_id'], expected_sequence=0)
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: advance(), range(2)))
        queued = advance()
    assert queued['stage'] == 'queued'
    entries = client.get('/api/v1/playlist').json()['entries']
    assert [entry['id'] for entry in entries] == [queued['entry_id']]
    assert client.get(run).json() == queued
    assert queued in client.get(path).json()
    assert client.post('/api/v1/playlist/entries/' + queued['entry_id'] + '/remove',
                       json={'expected_revision':1}).status_code == 200
    assert advance() == queued
    assert client.get('/api/v1/playlist').json()['entries'] == []
    client.post('/api/v1/articles/' + article['id'] + '/decision', json={'decision':'rejected'})
    resumed = client.post(path + '/' + reuse['request_id'] + '/advance', json={}).json()
    assert resumed['error'] and resumed['job_id'] is None
