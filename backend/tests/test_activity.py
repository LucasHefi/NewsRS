import base64
import json
import sqlite3
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import ArticleDecision, GenerationJobEvent, LyricRevision, PlaylistEvent, TrackDecision
from newsrs.rss_fetch import FeedResponse
from test_job_queue import fixture_queue
from test_playlist import make_track


def test_empty_timeline(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    response = TestClient(app).get('/api/v1/activity')
    assert response.status_code == 200 and response.json() == {'events': [], 'next_cursor': None}


def test_feed_decisions_and_assignments_are_visible_pageable_and_survive_restore(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Fiktivní zdroj', 'url': 'https://example.org/feed'}).json()
    path = '/api/v1/feeds/' + feed['id']
    body = {'data': b'''<rss><channel><item><guid>one</guid><title>Prvni</title>
      <link>https://example.org/1</link></item><item><guid>two</guid><title>Druha</title>
      <link>https://example.org/2</link></item></channel></rss>'''}
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body['data'], None, None, url))
    assert client.post(path + '/refresh').json()['added'] == 2
    article = next(item for item in client.get('/api/v1/articles').json() if item['title'] == 'Prvni')
    assert client.post('/api/v1/articles/' + article['id'] + '/decision', json={'decision': 'selected'}).status_code == 200
    body['data'] = b'''<rss><channel><item><guid>one</guid><title>Sporna</title>
      <description>PRIVATE-SUMMARY</description><link>https://example.org/2</link></item></channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    endpoint = path + '/conflicts/' + conflict['id']
    # Equal timestamps across the new event kinds exercise the shared cursor.
    monkeypatch.setattr('newsrs.feed_conflicts.utc_now', lambda: datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert client.post(endpoint + '/decision', json={'action': 'skip', 'expected_state': 'pending'}).status_code == 200
    assert client.post(endpoint + '/decision', json={'action': 'reopen', 'expected_state': 'skipped'}).status_code == 200
    candidate = conflict['snapshot']['candidates'][0]
    assert client.post(endpoint + '/assign', json={'article_id': candidate['id'],
                       'expected_revision_id': candidate['revision_id']}).status_code == 200
    assert client.post(endpoint + '/decision', json={'action': 'reopen', 'expected_state': 'assigned'}).status_code == 200
    body['data'] = b'''<rss><channel><item><guid>new</guid><title>Nova A</title>
      <description>PRIVATE-SUMMARY</description></item><item><guid>new</guid><title>Nova B</title></item></channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    new = next(c for c in client.get(path + '/conflicts').json()['items'] if c['snapshot']['item']['title'] == 'Nova A')
    assert client.post(path + '/conflicts/' + new['id'] + '/create-article',
                       json={'expected_state': 'pending'}).status_code == 200

    response = client.get('/api/v1/activity', params={'category': 'article', 'limit': 100})
    assert response.status_code == 200 and response.headers['cache-control'] == 'private, no-store'
    events = response.json()['events']
    assert {(event['kind'], event['action'], event['title']) for event in events} == {
        ('article', 'selected', 'Prvni'), ('feed_conflict', 'skip', 'Sporna'),
        ('feed_conflict', 'reopen', 'Sporna'), ('feed_assignment', 'assigned', 'Sporna'),
        ('feed_assignment', 'created', 'Nova A')}
    assert len(events) == 6  # Both reopen decisions remain visible.
    assert all(event['sequence'] is None for event in events if event['kind'].startswith('feed_'))
    assert 'PRIVATE-SUMMARY' not in response.text and 'example.org' not in response.text
    assert all(event['kind'] not in ('feed_conflict', 'feed_assignment')
               for event in client.get('/api/v1/activity', params={'category': 'music'}).json()['events'])
    pages, cursor = [], None
    while True:
        params = {'category': 'article', 'limit': 1}
        if cursor: params['cursor'] = cursor
        page = client.get('/api/v1/activity', params=params).json()
        pages.extend(page['events'])
        cursor = page['next_cursor']
        if cursor is None: break
        assert len(pages) <= len(events)
    assert pages == events
    archive = tmp_path / 'feed-activity.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-activity'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get('/api/v1/activity', params={'category': 'article', 'limit': 100}).json()['events'] == events
    with sqlite3.connect(restored / 'newsrs.sqlite3') as database:
        database.execute('DROP TRIGGER feed_conflict_records_no_evidence_update')
        database.execute('UPDATE feed_conflict_records SET snapshot=? WHERE id=?',
                         (json.dumps({'item': {'title': 'PRIVATE-CORRUPTED'}, 'candidates': 'invalid'}), conflict['id']))
    corrupt = client.get('/api/v1/activity', params={'category': 'article'})
    assert corrupt.status_code == 500 and 'PRIVATE-CORRUPTED' not in corrupt.text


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
