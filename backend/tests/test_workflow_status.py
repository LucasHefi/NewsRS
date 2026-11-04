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
