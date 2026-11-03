import base64
import json
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import ArticleDecision, GenerationJobEvent, LyricRevision, PlaylistEvent, TrackDecision
from test_job_queue import fixture_queue
from test_playlist import make_track


def test_empty_timeline(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    response = TestClient(app).get('/api/v1/activity')
    assert response.status_code == 200 and response.json() == {'events': [], 'next_cursor': None}


def seed(tmp_path, monkeypatch):
    _, engine, queue, spec, client, _, article, _, lyric = fixture_queue(tmp_path, monkeypatch)
    track = make_track(tmp_path, queue, spec, 'activity-track')
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision':'approved','expected_sequence':0}).status_code == 201
    assert client.post('/api/v1/playlist/entries', json={'artifact_id':track,'expected_revision':0}).status_code == 201
    same = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with Session(engine) as session:
        job_sequence = session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id == track))
        session.add_all([
            ArticleDecision(article_id=article['id'], revision_id=article['current_revision_id'], sequence=2, decision='selected', created_at=same),
            LyricRevision(document_id=lyric['id'], sequence=3, title='Zkušební text', body='DŮVĚRNÝ OBSAH TEXTU', status='draft', created_at=same),
            LyricRevision(document_id=lyric['id'], sequence=4, title='Další znění', body='DALŠÍ DŮVĚRNÝ OBSAH', status='draft', created_at=same),
            GenerationJobEvent(job_id=track, sequence=job_sequence + 1, event='interrupted', attempt=1, created_at=same),
            TrackDecision(artifact_id=track, sequence=2, decision='draft', created_at=same),
            PlaylistEvent(revision=2, action='reordered', artifact_id=None, order_json='[]', created_at=same),
        ])
        session.commit()
    return client, engine


def test_timeline_pages_without_duplicates_across_equal_times(tmp_path, monkeypatch):
    client, engine = seed(tmp_path, monkeypatch)
    first = client.get('/api/v1/activity?limit=100')
    assert first.status_code == 200 and first.headers['cache-control'] == 'private, no-store'
    expected = first.json()['events']
    assert {item['kind'] for item in expected} == {'article', 'lyric', 'music_job', 'music_review', 'playlist'}
    assert 'DŮVĚRNÝ OBSAH TEXTU' not in first.text and 'DALŠÍ DŮVĚRNÝ OBSAH' not in first.text and 'example.org' not in first.text
    result, cursor = [], None
    while True:
        params = {'limit': 2}
        if cursor: params['cursor'] = cursor
        page = client.get('/api/v1/activity', params=params).json()
        result.extend(page['events']); cursor = page['next_cursor']
        if cursor is None: break
        assert len(result) <= len(expected)
    assert result == expected
    assert len({(event['kind'], event['id']) for event in result}) == len(result)
    ties = [event for event in result if event['at'] == '2026-01-01T00:00:00.000000Z']
    assert len(ties) == 6
    engine.dispose()


def test_filters_and_cursor_validation(tmp_path, monkeypatch):
    client, engine = seed(tmp_path, monkeypatch)
    music = client.get('/api/v1/activity', params={'category':'music','limit':1}).json()
    assert music['events'][0]['kind'].startswith('music_') and music['next_cursor']
    assert client.get('/api/v1/activity', params={'category':'article','cursor':music['next_cursor']}).status_code == 422
    for cursor in ['not-a-valid-cursor', 'x' * 513, base64.urlsafe_b64encode(json.dumps({'v':1,'at':'bad','kind':'article','id':'x','category':'all'}).encode()).decode()]:
        assert client.get('/api/v1/activity', params={'cursor':cursor}).status_code == 422
    assert client.get('/api/v1/activity', params={'category':'not-a-category'}).status_code == 422
    assert client.get('/api/v1/activity', params={'limit':101}).status_code == 422
    engine.dispose()


def test_newer_event_does_not_shift_existing_cursor(tmp_path, monkeypatch):
    client, engine = seed(tmp_path, monkeypatch)
    initial = client.get('/api/v1/activity', params={'limit':2}).json()
    expected_ids = {(e['kind'], e['id']) for e in client.get('/api/v1/activity', params={'limit':100}).json()['events']}
    with Session(engine) as session:
        existing = session.scalar(select(ArticleDecision).limit(1))
        session.add(ArticleDecision(article_id=existing.article_id, revision_id=existing.revision_id, sequence=3,
                                    decision='deferred', created_at=datetime(2099, 1, 1, tzinfo=timezone.utc)))
        session.commit()
    events = list(initial['events']); cursor = initial['next_cursor']
    while cursor:
        page = client.get('/api/v1/activity', params={'limit':2,'cursor':cursor}).json()
        events.extend(page['events']); cursor = page['next_cursor']
    assert {(e['kind'], e['id']) for e in events} == expected_ids
    assert client.get('/api/v1/activity', params={'limit':1}).json()['events'][0]['at'].startswith('2099-')
    engine.dispose()
