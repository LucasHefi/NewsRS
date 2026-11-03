import sqlite3

import pytest
from fastapi.testclient import TestClient

from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse

INITIAL = b'''<rss><channel>
<item><guid>one</guid><title>Prvni</title><link>https://example.org/1</link></item>
<item><guid>two</guid><title>Druha</title><link>https://example.org/2</link></item>
</channel></rss>'''
CONFLICT = b'''<rss><channel><item><guid>one</guid><title>Sporna</title>
<link>https://example.org/2</link><description>Obsah</description></item></channel></rss>'''


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    database = tmp_path / 'newsrs.sqlite3'
    upgrade_database(database)
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zdroj', 'url': 'https://example.org/feed'}).json()
    current = {'body': INITIAL}
    calls = []
    def fetch(url, **headers):
        calls.append(headers)
        return FeedResponse(200, current['body'], '"etag"', None, url)
    monkeypatch.setattr('newsrs.refresh.fetch_feed', fetch)
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").json()['added'] == 2
    current['body'] = CONFLICT
    return client, feed, current, calls, database


def test_conflict_is_reviewable_skippable_and_reopened_without_modifying_articles(setup, monkeypatch):
    client, feed, current, calls, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    articles = client.get('/api/v1/articles').json()
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    listing = client.get(path + '/conflicts').json()
    assert listing['next_offset'] is None and len(listing['items']) == 1
    conflict = listing['items'][0]
    assert conflict['snapshot']['item']['title'] == 'Sporna'
    assert conflict['snapshot']['item']['summary'] == 'Obsah'
    assert len(conflict['snapshot']['candidates']) == 2
    assert set(reason for candidate in conflict['snapshot']['candidates'] for reason in candidate['matched_by']) == {'identity', 'external_id', 'url'}
    assert all(candidate['revision_id'] for candidate in conflict['snapshot']['candidates'])
    decision = path + '/conflicts/' + conflict['id'] + '/decision'
    assert client.post(decision, json={'action': 'skip', 'expected_state': 'pending'}).json()['state'] == 'skipped'
    assert client.post(decision, json={'action': 'skip', 'expected_state': 'pending'}).status_code == 409
    assert client.get(path + '/conflicts').json()['items'] == []
    assert client.get(path + '/conflicts?state=skipped').json()['items'][0]['id'] == conflict['id']
    assert client.get('/api/v1/articles').json() == articles
    assert client.get('/api/v1/feeds').json()[0]['last_refresh_conflicts'] == 0
    assert client.post(path + '/refresh').json()['conflicts'] == 0
    assert calls[-1]['etag'] is None
    assert client.post(path + '/refresh').json()['conflicts'] == 0
    assert calls[-1]['etag'] == '"etag"'
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(304, b'', None, None, url))
    assert client.post(path + '/refresh').json()['unchanged'] is True
    assert client.post(decision, json={'action': 'reopen', 'expected_state': 'skipped'}).json()['state'] == 'pending'
    assert client.get('/api/v1/feeds').json()[0]['last_refresh_conflicts'] == 1
    def fetch_again(url, **headers):
        calls.append(headers)
        return FeedResponse(200, current['body'], '"etag"', None, url)
    monkeypatch.setattr('newsrs.refresh.fetch_feed', fetch_again)
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    assert calls[-1]['etag'] is None
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT action FROM feed_conflict_decisions ORDER BY rowid').fetchall() == [('skip',), ('reopen',)]
        with pytest.raises(sqlite3.IntegrityError): db.execute('DELETE FROM feed_conflict_decisions')
        with pytest.raises(sqlite3.IntegrityError): db.execute("UPDATE feed_conflict_records SET snapshot='{}'")


def test_missing_item_remains_pending_and_changed_snapshot_requires_new_review(setup, tmp_path, monkeypatch):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    current['body'] = INITIAL
    assert client.post(path + '/refresh').json()['conflicts'] == 0
    assert client.get('/api/v1/feeds').json()[0]['last_refresh_conflicts'] == 0
    assert client.get(path + '/conflicts').json()['items'][0]['id'] == conflict['id']
    assert any(issue['key'] == 'feeds' for issue in client.get('/api/v1/alerts').json()['issues'])
    assert client.post(path + '/conflicts/' + conflict['id'] + '/decision', json={'action': 'skip', 'expected_state': 'pending'}).status_code == 200
    current['body'] = CONFLICT.replace(b'Sporna', b'Nova podoba')
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    pending = client.get(path + '/conflicts').json()['items']
    assert len(pending) == 1 and pending[0]['id'] != conflict['id']
    archive = tmp_path / 'conflicts.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-conflicts'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get(path + '/conflicts').json()['items'] == pending
    assert client.get(path + '/conflicts?state=skipped').json()['items'][0]['id'] == conflict['id']
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT action FROM feed_conflict_decisions').fetchall() == [('skip',)]


def test_conflict_record_limit_rolls_back_refresh(setup, monkeypatch):
    client, feed, _, _, _ = setup
    monkeypatch.setattr('newsrs.feed_conflicts.MAX_RECORDS_PER_FEED', 0)
    path = f"/api/v1/feeds/{feed['id']}"
    before = client.get('/api/v1/articles').json()
    assert client.post(path + '/refresh').status_code == 507
    assert client.get('/api/v1/articles').json() == before
    assert client.get(path + '/conflicts').json()['items'] == []


def test_changed_matching_article_revision_requires_another_decision(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    old = client.get(path + '/conflicts').json()['items'][0]
    decision = path + '/conflicts/' + old['id'] + '/decision'
    assert client.post(decision, json={'action': 'skip', 'expected_state': 'pending'}).status_code == 200
    current['body'] = INITIAL.replace(b'Druha', b'Druha zmenena')
    assert client.post(path + '/refresh').json()['conflicts'] == 0
    current['body'] = CONFLICT
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    new = client.get(path + '/conflicts').json()['items'][0]
    assert new['id'] != old['id']
    assert any(candidate['title'] == 'Druha zmenena' for candidate in new['snapshot']['candidates'])
    other = client.post('/api/v1/feeds', json={'title': 'Jiny', 'url': 'https://other.example/feed'}).json()['id']
    assert client.post(f'/api/v1/feeds/{other}/conflicts/{new["id"]}/decision',
                       json={'action': 'skip', 'expected_state': 'pending'}).status_code == 404
