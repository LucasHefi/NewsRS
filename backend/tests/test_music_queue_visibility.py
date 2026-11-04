"""Find and operate on waiting jobs even when history spans many pages."""
from uuid import uuid4

from newsrs.job_queue import JobSpec
from test_job_queue import fixture_queue


def test_waiting_filter_and_next_supported_are_independent_of_history_pages(tmp_path, monkeypatch):
    _, engine, queue, generic, client, *_ = fixture_queue(tmp_path, monkeypatch)
    try:
        unsupported, _ = queue.enqueue('unsupported', generic)  # The daemon currently runs only YuE2.
        spec = JobSpec(generic.lyric_revision_id, 'yue2', 'yue2-3b-q8_0', 45, 42)
        first, _ = queue.enqueue('waiting-first', spec)
        for _ in range(25):
            completed, _ = queue.enqueue(str(uuid4()), spec)
            queue.cancel(completed.id)
        second, _ = queue.enqueue('waiting-second', spec)

        page = client.get('/api/v1/music/jobs', params={'limit': 20}).json()
        assert first.id not in [row['id'] for row in page]
        response = client.get('/api/v1/music/jobs/next')
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        assert response.json()['job']['id'] == first.id
        assert [row['id'] for row in client.get('/api/v1/music/jobs', params={'status':'queued'}).json()] == [second.id, first.id, unsupported.id]
        assert [row['id'] for row in client.get('/api/v1/music/jobs', params={'status':'queued','limit':1,'offset':1}).json()] == [first.id]
        assert client.get('/api/v1/music/jobs', params={'status':'unknown'}).status_code == 422

        queue.cancel(first.id)
        assert client.get('/api/v1/music/jobs/next').json()['job']['id'] == second.id
        queue.cancel(second.id)
        assert client.get('/api/v1/music/jobs/next').json() == {'job':None}
        assert client.get('/api/v1/music/jobs/active').json()['waiting'] == 1
    finally:
        engine.dispose()
