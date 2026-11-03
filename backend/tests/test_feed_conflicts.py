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


def test_different_same_guid_items_are_preserved_for_review_without_changing_selected_article(setup):
    client, feed, current, calls, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    articles = client.get('/api/v1/articles').json()
    target = next(article for article in articles if article['title'] == 'Prvni')
    assert client.post(f"/api/v1/articles/{target['id']}/decision", json={'decision': 'selected'}).status_code == 200
    selected = next(article for article in client.get('/api/v1/articles').json() if article['id'] == target['id'])
    one = b'<item><guid>one</guid><title>Podoba A</title><description>Prvni popis</description></item>'
    two = b'<item><guid>one</guid><title>Podoba B</title><description>Druhy popis</description></item>'
    extra = b'<item><guid>three</guid><title>Samostatna</title></item>'
    current['body'] = b'<rss><channel>' + one + two + extra + b'</channel></rss>'
    result = client.post(path + '/refresh').json()
    assert result['added'] == 1 and result['updated'] == 0 and result['conflicts'] == 2
    assert result['changed'] == result['selections_stale'] == 0
    unchanged = next(article for article in client.get('/api/v1/articles').json() if article['id'] == target['id'])
    assert unchanged == selected and unchanged['decision_stale'] is False
    items = client.get(path + '/conflicts').json()['items']
    assert {item['snapshot']['item']['title'] for item in items} == {'Podoba A', 'Podoba B'}
    for item in items:
        assert [c['id'] for c in item['snapshot']['candidates']] == [target['id']]
        peers = item['snapshot']['batch_peers']
        assert peers['count'] == 1 and len(peers['items']) == 1
        assert {'identity', 'external_id', 'stored_article'} <= set(peers['items'][0]['matched_by'])
    first = next(item for item in items if item['snapshot']['item']['title'] == 'Podoba A')
    assert client.post(path + '/conflicts/' + first['id'] + '/decision',
                       json={'action': 'skip', 'expected_state': 'pending'}).status_code == 200
    # Reordering the same response must not manufacture a new observation.
    current['body'] = b'<rss><channel>' + two + extra + one + b'</channel></rss>'
    repeated = client.post(path + '/refresh').json()
    assert repeated['conflicts'] == 1 and calls[-1]['etag'] is None
    remaining = client.get(path + '/conflicts').json()['items']
    assert len(remaining) == 1 and remaining[0]['id'] != first['id']
    assert client.get(path + '/conflicts?state=skipped').json()['items'][0]['id'] == first['id']
    assert next(article for article in client.get('/api/v1/articles').json() if article['id'] == target['id']) == selected
    assert client.post(path + '/conflicts/' + remaining[0]['id'] + '/decision',
                       json={'action': 'skip', 'expected_state': 'pending'}).status_code == 200
    assert client.post(path + '/refresh').json()['conflicts'] == 0
    assert calls[-1]['etag'] is None
    assert client.post(path + '/refresh').json()['conflicts'] == 0
    assert calls[-1]['etag'] == '"etag"'
    assert next(article for article in client.get('/api/v1/articles').json() if article['id'] == target['id']) == selected


def test_batch_conflict_without_saved_article_is_visible_and_other_items_are_imported(setup):
    client, _, current, _, _ = setup
    feed = client.post('/api/v1/feeds', json={'title': 'Dalsi', 'url': 'https://other.example/feed'}).json()
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = b'''<rss><channel>
      <item><guid>a</guid><link>https://other.example/shared</link><title>Prvni podoba</title></item>
      <item><guid>b</guid><link>https://other.example/shared</link><title>Druha podoba</title></item>
      <item><guid>c</guid><title>Jednoznacna</title></item>
      <item><guid>c</guid><title>Jednoznacna</title></item>
      </channel></rss>'''
    result = client.post(path + '/refresh').json()
    assert result['added'] == 1 and result['updated'] == 0 and result['conflicts'] == 2
    items = client.get(path + '/conflicts').json()['items']
    assert len(items) == 2 and all(item['snapshot']['candidates'] == [] for item in items)
    assert all(item['snapshot']['batch_peers']['items'][0]['matched_by'] == ['url'] for item in items)
    assert [a['title'] for a in client.get('/api/v1/articles').json() if a['feed_id'] == feed['id']] == ['Jednoznacna']


def test_changing_an_unshown_batch_peer_invalidates_skip_decision(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    def xml(changed=False):
        items = [f'<item><guid>one</guid><title>Podoba {i}</title><description>{"zmena" if changed and i == 6 else "obsah"}</description></item>' for i in range(7)]
        return ('<rss><channel>' + ''.join(items) + '</channel></rss>').encode()
    current['body'] = xml()
    assert client.post(path + '/refresh').json()['conflicts'] == 7
    items = client.get(path + '/conflicts').json()['items']
    first = next(item for item in items if item['snapshot']['item']['title'] == 'Podoba 0')
    peers = first['snapshot']['batch_peers']
    assert peers['count'] == 6 and len(peers['items']) == 5
    assert client.post(path + '/conflicts/' + first['id'] + '/decision',
                       json={'action': 'skip', 'expected_state': 'pending'}).status_code == 200
    current['body'] = xml(changed=True)
    assert client.post(path + '/refresh').json()['conflicts'] == 7
    new = [item for item in client.get(path + '/conflicts').json()['items']
           if item['snapshot']['item']['title'] == 'Podoba 0']
    assert len(new) == 1 and new[0]['id'] != first['id']


def test_oversized_conflict_evidence_is_rejected_before_database_write(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from newsrs.feed_conflicts import record_conflict
    monkeypatch.setattr('newsrs.feed_conflicts.ensure_current_revision', lambda session, article: SimpleNamespace(id=article.id))
    entry = SimpleNamespace(identity_key='key', external_id='"' * 2048, url='"' * 2048,
                            title='"' * 1000, summary='"' * 20000, published_at=None)
    matches = [SimpleNamespace(id=str(i), identity_key='key', external_id=entry.external_id,
                               url=entry.url, title='"' * 1000) for i in range(3)]
    class NoWrites:
        def execute(self, *_args, **_kwargs):
            pytest.fail('Oversized evidence must be rejected before any database write')
    with pytest.raises(HTTPException) as error:
        record_conflict(NoWrites(), 'feed', entry, matches, '2026-11-03T00:00:00Z')
    assert error.value.status_code == 507


def test_batch_conflicts_survive_backup_and_restore(setup, tmp_path, monkeypatch):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = b'''<rss><channel>
      <item><guid>one</guid><title>Podoba A</title><description>Popis A</description></item>
      <item><guid>one</guid><title>Podoba B</title><description>Popis B</description></item>
      </channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    pending = client.get(path + '/conflicts').json()['items']
    assert len(pending) == 2
    archive = tmp_path / 'batch-conflicts.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-batch-conflicts'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get(path + '/conflicts').json()['items'] == pending
