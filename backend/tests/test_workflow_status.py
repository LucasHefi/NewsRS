from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database
from test_job_queue import fixture_queue
from test_playlist import make_track


def test_empty_and_unavailable_database_are_distinct(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    client = TestClient(app)
    assert client.get('/api/v1/workflow/status').status_code == 503
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    assert client.get('/api/v1/workflow/status').json() == {
        'selected_articles': 0, 'approved_lyrics': 0, 'lyric_documents': 0, 'track_records': 0, 'playlist_entries': 0,
    }


def test_workflow_counts_follow_current_records_and_do_not_assert_usability(tmp_path, monkeypatch):
    _, _, queue, spec, client, feed, _, xml, lyric = fixture_queue(tmp_path, monkeypatch)
    url = '/api/v1/workflow/status'
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'private, no-store'
    assert response.json() == {'selected_articles': 1, 'approved_lyrics': 1, 'lyric_documents': 1, 'track_records': 0, 'playlist_entries': 0}

    track = make_track(tmp_path, queue, spec, 'workflow')
    assert client.get(url).json()['track_records'] == 1
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    assert client.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).status_code == 201
    assert client.get(url).json()['playlist_entries'] == 1

    # A refreshed article invalidates the old selection. Existing approved text,
    # music and playlist records remain visible, without implying they are usable.
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Changed</title></item></channel></rss>'
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    assert client.get(url).json() == {'selected_articles': 0, 'approved_lyrics': 1, 'lyric_documents': 1, 'track_records': 1, 'playlist_entries': 1}
    assert client.get('/api/v1/playlist/preview').json()['entries'][0]['source_current'] is False

    # An edited lyric has a new draft revision; older approvals do not count.
    edited = client.post(f"/api/v1/lyrics/{lyric['id']}/revisions", json={
        'expected_revision_id': lyric['current']['id'], 'title': 'Nový text', 'body': 'Sloka',
    })
    assert edited.status_code == 200
    assert client.get(url).json()['approved_lyrics'] == 0
    assert client.get(url).json()['lyric_documents'] == 1


def test_draft_still_counts_when_there_is_no_selected_news(tmp_path, monkeypatch):
    _, _, _, _, client, feed, _, xml, lyric = fixture_queue(tmp_path, monkeypatch)
    edited = client.post(f"/api/v1/lyrics/{lyric['id']}/revisions", json={
        'expected_revision_id': lyric['current']['id'], 'title': 'Rozepsaný text', 'body': 'Sloka',
    })
    assert edited.status_code == 200
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Changed</title></item></channel></rss>'
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    assert client.get('/api/v1/workflow/status').json() == {
        'selected_articles': 0, 'approved_lyrics': 0, 'lyric_documents': 1, 'track_records': 0, 'playlist_entries': 0,
    }


def test_article_lyrics_existence_includes_extra_and_historical_sources(tmp_path, monkeypatch):
    from test_lyrics import _manual_multi_fixture
    from newsrs.rss_fetch import FeedResponse
    from uuid import uuid4
    client, feed, articles = _manual_multi_fixture(tmp_path, monkeypatch)
    first, second = articles
    url = lambda article: f"/api/v1/workflow/articles/{article['id']}/lyrics"
    assert client.get(url(first)).json() == {'related_lyrics_exist': False}
    assert client.get(url(second)).json() == {'related_lyrics_exist': False}
    result = client.post('/api/v1/lyrics', json={
        'article_id':first['id'], 'article_revision_id':first['current_revision_id'],
        'title':'Soukromý zkušební text', 'body':'Testovací sloka',
        'additional_sources':[{'article_id':second['id'], 'article_revision_id':second['current_revision_id']}],
    })
    assert result.status_code == 201
    for article in articles:
        response = client.get(url(article))
        assert response.json() == {'related_lyrics_exist': True}
        assert response.headers['cache-control'] == 'private, no-store'
        assert 'Soukromý' not in response.text and 'sloka' not in response.text
    changed = b'<rss><channel><item><guid>1</guid><title>Zmena 1</title></item><item><guid>2</guid><title>Zmena 2</title></item></channel></rss>'
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, changed, None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    assert client.get(url(first)).json() == {'related_lyrics_exist': True}
    assert client.get(url(second)).json() == {'related_lyrics_exist': True}
    assert client.get('/api/v1/workflow/articles/not-a-uuid/lyrics').status_code == 404
    assert client.get(f'/api/v1/workflow/articles/{uuid4()}/lyrics').status_code == 404
