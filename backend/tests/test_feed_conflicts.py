import sqlite3
import tracemalloc
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse
from newsrs.rss_parse import parse_feed
from newsrs.refresh import _batch_conflicts

INITIAL = b'''<rss><channel>
<item><guid>one</guid><title>Prvni</title><link>https://example.org/1</link></item>
<item><guid>two</guid><title>Druha</title><link>https://example.org/2</link></item>
</channel></rss>'''
CONFLICT = b'''<rss><channel><item><guid>one</guid><title>Sporna</title>
<link>https://example.org/2</link><description>Obsah</description></item></channel></rss>'''


def test_previous_batch_fingerprint_remains_valid():
    body = b'''<rss><channel><item><guid>same</guid><title>Prvni</title></item>
    <item><guid>same</guid><title>Druha</title></item>
    <item><guid>same</guid><title>Treti</title></item></channel></rss>'''
    entries = parse_feed(body, 'https://example.org/feed')
    peers = _batch_conflicts(entries, [[], [], []])[0]
    # Fingerprint captured from the previous release: changing it would
    # reopen previously skipped records even when the source did not change.
    assert peers['fingerprint'] == '0335d67ae5d17294d32e89b0e8ec62f87bf3e758f4f104fd7d4d590564440da8'


def test_large_ambiguous_batch_has_bounded_memory_and_records_all_peers():
    body = ('<rss><channel>' + ''.join(
        f'<item><guid>same</guid><title>Zprava {i}</title></item>' for i in range(1000))
        + '</channel></rss>').encode()
    entries = parse_feed(body, 'https://example.org/feed')
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    baseline, _ = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    try:
        groups = _batch_conflicts(entries, [[] for _ in entries])
        _, peak = tracemalloc.get_traced_memory()
    finally:
        if not tracing:
            tracemalloc.stop()
    assert len(groups) == 1000
    assert all(group['count'] == 999 and len(group['items']) == 5 for group in groups.values())
    assert peak - baseline < 12 * 1024 * 1024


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


def test_candidate_comparison_preserves_captured_revision_and_shows_current_change(setup, tmp_path, monkeypatch):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    original = next(a for a in client.get('/api/v1/articles').json() if a['title'] == 'Prvni')
    assert client.post(f"/api/v1/articles/{original['id']}/decision", json={'decision': 'selected'}).status_code == 200
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    captured_id = next(c['revision_id'] for c in conflict['snapshot']['candidates'] if c['id'] == original['id'])
    url = path + '/conflicts/' + conflict['id'] + '/candidates/' + original['id']
    first = client.get(url)
    assert first.status_code == 200 and first.headers['cache-control'] == 'no-store'
    assert first.json()['captured']['id'] == captured_id
    assert first.json()['captured']['title'] == 'Prvni'
    assert first.json()['current']['id'] == captured_id
    assert first.json()['changed_since_capture'] is False
    assert first.json()['decision'] == 'selected' and first.json()['decision_stale'] is False

    current['body'] = INITIAL.replace(b'Prvni', b'Prvni zmenena').replace(
        b'</channel>', b'<item><guid>three</guid><title>Treti</title></item></channel>')
    assert client.post(path + '/refresh').json()['changed'] == 1
    current_article = client.get('/api/v1/articles', params={'article_id': original['id']}).json()
    comparison = client.get(url).json()
    assert comparison['captured']['id'] == captured_id and comparison['captured']['title'] == 'Prvni'
    assert comparison['current']['title'] == 'Prvni zmenena'
    assert comparison['changed_since_capture'] is True and comparison['decision_stale'] is True
    assert client.get('/api/v1/articles', params={'article_id': original['id']}).json() == current_article
    third = next(a for a in client.get('/api/v1/articles').json() if a['title'] == 'Treti')
    assert client.get(path + '/conflicts/' + conflict['id'] + '/candidates/' + third['id']).status_code == 404
    assert client.get(path + '/conflicts/00000000-0000-0000-0000-000000000000/candidates/' + original['id']).status_code == 404

    archive = tmp_path / 'candidate-comparison.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-comparison'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get(url).json() == comparison


@pytest.mark.parametrize('target_title,blocked_field,expected_url,expected_external', [
    ('Prvni', 'blocked_url', None, 'one'),
    ('Druha', 'blocked_external_id', 'https://example.org/2', None),
])
def test_assign_conflict_is_audited_preserves_other_article_and_reuses_only_exact_evidence(
        setup, tmp_path, monkeypatch, target_title, blocked_field, expected_url, expected_external):
    client, feed, current, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    before = client.get('/api/v1/articles').json()
    target = next(a for a in before if a['title'] == target_title)
    other = next(a for a in before if a['id'] != target['id'])
    assert client.post(f"/api/v1/articles/{target['id']}/decision", json={'decision': 'selected'}).status_code == 200
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    candidate = next(c for c in conflict['snapshot']['candidates'] if c['id'] == target['id'])
    base = path + '/conflicts/' + conflict['id']
    preview = client.get(base + '/candidates/' + target['id']).json()['assignment_proposal']
    assert preview['available'] and preview[blocked_field]
    assert preview['result']['url'] == expected_url and preview['result']['external_id'] == expected_external
    request = {'article_id': target['id'], 'expected_revision_id': candidate['revision_id']}
    assigned = client.post(base + '/assign', json=request)
    assert assigned.status_code == 200 and assigned.json()['state'] == 'assigned'
    changed = client.get('/api/v1/articles', params={'article_id': target['id']}).json()[0]
    assert changed['title'] == 'Sporna' and changed['summary'] == 'Obsah'
    assert changed['url'] == expected_url and changed['decision_stale'] is True
    assert client.get('/api/v1/articles', params={'article_id': other['id']}).json() == [other]
    assert client.get(path + '/conflicts?state=assigned').json()['items'][0]['assignment']['article_id'] == target['id']
    assert client.post(base + '/assign', json=request).status_code == 409
    with sqlite3.connect(database) as db:
        db.execute('PRAGMA foreign_keys=ON')
        row = db.execute('SELECT previous_revision_id,result_revision_id FROM feed_conflict_assignments').fetchone()
        assert row == (candidate['revision_id'], assigned.json()['revision_id'])
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('DELETE FROM feed_conflict_assignments')
    repeat = client.post(path + '/refresh').json()
    assert repeat['conflicts'] == 0 and repeat['changed'] == 0
    assert client.get('/api/v1/articles', params={'article_id': target['id']}).json() == [changed]
    archive = tmp_path / 'assigned.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-assigned'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get(path + '/conflicts?state=assigned').json()['items'][0]['id'] == conflict['id']
    assert client.post(path + '/refresh').json()['conflicts'] == 0
    assert client.post(base + '/decision', json={'action': 'reopen', 'expected_state': 'assigned'}).json()['state'] == 'pending'
    assert client.get('/api/v1/articles', params={'article_id': target['id']}).json() == [changed]
    assert client.post(path + '/refresh').json()['conflicts'] == 1


def test_assignment_refuses_changed_or_missing_observation_without_mutation(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    candidate = conflict['snapshot']['candidates'][0]
    request = {'article_id': candidate['id'], 'expected_revision_id': candidate['revision_id']}
    current['body'] = INITIAL
    assert client.post(path + '/refresh').status_code == 200
    before = client.get('/api/v1/articles').json()
    response = client.post(path + '/conflicts/' + conflict['id'] + '/assign', json=request)
    assert response.status_code == 409
    assert client.get('/api/v1/articles').json() == before
    assert client.get(path + '/conflicts').json()['items'][0]['id'] == conflict['id']


def test_concurrent_assignments_make_only_one_revision_and_decision(setup):
    client, feed, _, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    candidate = conflict['snapshot']['candidates'][0]
    url = path + '/conflicts/' + conflict['id'] + '/assign'
    payload = {'article_id': candidate['id'], 'expected_revision_id': candidate['revision_id']}
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: client.post(url, json=payload).status_code, range(2)))
    assert sorted(statuses) == [200, 409]
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM feed_conflict_assignments').fetchone() == (1,)
        assert db.execute('SELECT count(*) FROM article_revisions WHERE article_id=?', (candidate['id'],)).fetchone() == (2,)


def test_changing_assigned_source_reopens_review(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    candidate = conflict['snapshot']['candidates'][0]
    base = path + '/conflicts/' + conflict['id']
    assert client.post(base + '/assign', json={'article_id': candidate['id'], 'expected_revision_id': candidate['revision_id']}).status_code == 200
    current['body'] = CONFLICT.replace(b'Obsah', b'Jiny obsah')
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    assert client.get(path + '/conflicts').json()['items'][0]['id'] != conflict['id']


def test_assigned_identity_does_not_silently_rematch_after_the_url_changes(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    candidate = next(c for c in conflict['snapshot']['candidates'] if c['title'] == 'Druha')
    base = path + '/conflicts/' + conflict['id']
    assert client.post(base + '/assign', json={'article_id': candidate['id'], 'expected_revision_id': candidate['revision_id']}).status_code == 200
    before = client.get('/api/v1/articles').json()
    # The new URL no longer matches Druha; the GUID alone matches Prvni.
    # It must not be silently applied to Prvni after the user chose Druha.
    current['body'] = b'''<rss><channel><item><guid>one</guid><title>Changed</title>
      <link>https://example.org/new</link></item></channel></rss>'''
    result = client.post(path + '/refresh').json()
    assert result['conflicts'] == 1 and result['updated'] == 0
    assert client.get('/api/v1/articles').json() == before
    pending = client.get(path + '/conflicts').json()['items']
    assert len(pending) == 1 and pending[0]['snapshot']['item']['title'] == 'Changed'


def test_assign_one_of_two_batch_variants_preserves_other_for_review(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = b'''<rss><channel>
      <item><guid>one</guid><title>Varianta A</title></item>
      <item><guid>one</guid><title>Varianta B</title></item>
      </channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    conflicts = client.get(path + '/conflicts').json()['items']
    selected = next(c for c in conflicts if c['snapshot']['item']['title'] == 'Varianta A')
    candidate = selected['snapshot']['candidates'][0]
    assert client.post(path + '/conflicts/' + selected['id'] + '/assign',
                       json={'article_id': candidate['id'], 'expected_revision_id': candidate['revision_id']}).status_code == 200
    result = client.post(path + '/refresh').json()
    assert result['conflicts'] == 1 and result['updated'] == 0
    pending = client.get(path + '/conflicts').json()['items']
    assert any(c['snapshot']['item']['title'] == 'Varianta B' for c in pending)
    assert client.get('/api/v1/articles', params={'article_id': candidate['id']}).json()[0]['title'] == 'Varianta A'


def test_backup_rejects_corrupt_active_assignment_pointer(setup, tmp_path):
    client, feed, _, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    with sqlite3.connect(database) as db:
        db.execute('DROP TRIGGER feed_conflict_records_valid_assignment')
        db.execute('UPDATE feed_conflict_records SET ignored_at=?, active_assignment_id=? WHERE id=?',
                   ('2026-11-03T00:00:00.000000Z', '00000000-0000-0000-0000-000000000000', conflict['id']))
    with pytest.raises(backup_bundle.BackupError, match='neplatné přiřazení'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'corrupt-assignment.zip')


def test_backup_rejects_tampered_assignment_evidence(setup, tmp_path):
    client, feed, _, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    candidate = conflict['snapshot']['candidates'][0]
    assert client.post(path + '/conflicts/' + conflict['id'] + '/assign',
                       json={'article_id': candidate['id'], 'expected_revision_id': candidate['revision_id']}).status_code == 200
    with sqlite3.connect(database) as db:
        db.execute('DROP TRIGGER feed_conflict_assignments_no_update')
        db.execute("UPDATE feed_conflict_assignments SET guard_fingerprint=?", ('0' * 64,))
    with pytest.raises(backup_bundle.BackupError, match='neplatné přiřazení'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'tampered-assignment.zip')


def test_create_article_from_unmatched_conflict_preserves_peers_and_backup(setup, tmp_path, monkeypatch):
    client, feed, current, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = b'''<rss><channel>
      <item><guid>new</guid><title>Varianta A</title><description>Obsah A</description><link>https://example.org/new</link><pubDate>Mon, 02 Nov 2026 11:00:00 +0100</pubDate></item>
      <item><guid>new</guid><title>Varianta B</title><description>Obsah B</description><link>https://example.org/new</link></item>
      </channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    conflicts = client.get(path + '/conflicts').json()['items']
    chosen = next(item for item in conflicts if item['snapshot']['item']['title'] == 'Varianta A')
    other = next(item for item in conflicts if item['id'] != chosen['id'])
    assert chosen['snapshot']['candidates'] == other['snapshot']['candidates'] == []
    assert chosen['creation_available'] and other['creation_available']
    url = path + '/conflicts/' + chosen['id'] + '/create-article'
    response = client.post(url, json={'expected_state': 'pending'})
    assert response.status_code == 200
    created = response.json()
    article = client.get('/api/v1/articles', params={'article_id': created['article_id']}).json()[0]
    assert (article['title'], article['summary'], article['url'], article['decision']) == (
        'Varianta A', 'Obsah A', 'https://example.org/new', None)
    assert client.post('/api/v1/articles/' + article['id'] + '/decision', json={'decision': 'selected'}).status_code == 200
    article = client.get('/api/v1/articles', params={'article_id': created['article_id']}).json()[0]
    assert article['decision'] == 'selected' and article['decision_stale'] is False
    assert client.post(url, json={'expected_state': 'pending'}).status_code == 409
    assert client.post(path + '/conflicts/' + other['id'] + '/create-article',
                       json={'expected_state': 'pending'}).status_code == 409
    assert client.get(path + '/conflicts').json()['items'][0]['creation_available'] is False
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM articles').fetchone() == (3,)
        assert db.execute('SELECT previous_revision_id,result_revision_id FROM feed_conflict_assignments').fetchone() == (
            created['revision_id'], created['revision_id'])
    assigned = client.get(path + '/conflicts?state=assigned').json()['items'][0]
    assert assigned['id'] == chosen['id'] and assigned['assignment']['created_article'] is True
    result = client.post(path + '/refresh').json()
    assert result['conflicts'] == 1 and result['added'] == result['updated'] == 0
    assert client.get('/api/v1/articles', params={'article_id': article['id']}).json() == [article]
    assert any(c['snapshot']['item']['title'] == 'Varianta B' for c in client.get(path + '/conflicts').json()['items'])
    current['body'] = current['body'].replace(b'Obsah B', b'Novy obsah B')
    result = client.post(path + '/refresh').json()
    assert result['conflicts'] == 1 and result['added'] == result['updated'] == 0
    assert client.get('/api/v1/articles', params={'article_id': article['id']}).json() == [article]

    archive = tmp_path / 'created-article.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-created'
    backup_bundle.restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get(path + '/conflicts?state=assigned').json()['items'][0]['assignment']['created_article'] is True
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    assert client.get('/api/v1/articles', params={'article_id': article['id']}).json() == [article]


def test_create_conflict_article_rejects_old_or_existing_candidate_without_changes(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    # The setup's conflict matches two existing articles, so cannot create.
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    before = client.get('/api/v1/articles').json()
    url = path + '/conflicts/' + conflict['id'] + '/create-article'
    assert client.post(url, json={'expected_state': 'pending'}).status_code == 409
    assert client.post(url, json={'expected_state': 'skipped'}).status_code == 422
    assert client.get('/api/v1/articles').json() == before
    current['body'] = b'''<rss><channel><item><guid>new</guid><title>A</title></item>
      <item><guid>new</guid><title>B</title></item></channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    unmatched = next(c for c in client.get(path + '/conflicts').json()['items'] if not c['snapshot']['candidates'])
    current['body'] = INITIAL
    assert client.post(path + '/refresh').status_code == 200
    assert client.post(path + '/conflicts/' + unmatched['id'] + '/create-article',
                       json={'expected_state': 'pending'}).status_code == 409
    assert client.get('/api/v1/articles').json() == before


def test_concurrent_creation_from_conflict_creates_exactly_one_article(setup):
    client, feed, current, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = b'''<rss><channel><item><guid>new</guid><title>A</title></item>
      <item><guid>new</guid><title>B</title></item></channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    conflict = client.get(path + '/conflicts').json()['items'][0]
    url = path + '/conflicts/' + conflict['id'] + '/create-article'
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: client.post(url, json={'expected_state': 'pending'}).status_code, range(2)))
    assert sorted(statuses) == [200, 409]
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM articles').fetchone() == (3,)
        assert db.execute('SELECT count(*) FROM feed_conflict_assignments').fetchone() == (1,)


def test_creation_evidence_is_rejected_as_older_schema_and_when_tampered(setup, tmp_path):
    client, feed, current, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = b'''<rss><channel><item><guid>new</guid><title>A</title></item>
      <item><guid>new</guid><title>B</title></item></channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    conflict = client.get(path + '/conflicts').json()['items'][0]
    assert client.post(path + '/conflicts/' + conflict['id'] + '/create-article',
                       json={'expected_state': 'pending'}).status_code == 200
    with sqlite3.connect(database) as db:
        db.execute("UPDATE alembic_version SET version_num='0026_feed_assignments'")
    with pytest.raises(backup_bundle.BackupError, match='neplatné přiřazení'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'wrong-version.zip', source_schema='0026_feed_assignments')
    with sqlite3.connect(database) as db:
        db.execute('UPDATE alembic_version SET version_num=?', (backup_bundle.SCHEMA,))
        db.execute('DROP TRIGGER feed_conflict_assignments_no_update')
        db.execute('UPDATE feed_conflict_assignments SET guard_fingerprint=?', ('0' * 64,))
    with pytest.raises(backup_bundle.BackupError, match='neplatné přiřazení'):
        backup_bundle.create_backup(tmp_path, tmp_path / 'tampered-creation.zip')


def test_created_article_and_skipped_alternatives_stabilize_on_repeat(setup, monkeypatch):
    client, feed, current, calls, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = b'''<rss><channel><item><guid>new</guid><title>A</title></item>
      <item><guid>new</guid><title>B</title></item></channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    conflict = next(c for c in client.get(path + '/conflicts').json()['items'] if c['snapshot']['item']['title'] == 'A')
    assert client.post(path + '/conflicts/' + conflict['id'] + '/create-article',
                       json={'expected_state': 'pending'}).status_code == 200
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    for item in client.get(path + '/conflicts').json()['items']:
        assert item['snapshot']['item']['title'] == 'B'
        assert client.post(path + '/conflicts/' + item['id'] + '/decision',
                           json={'action': 'skip', 'expected_state': 'pending'}).status_code == 200
    result = client.post(path + '/refresh').json()
    assert result['conflicts'] == result['added'] == result['updated'] == 0
    assert calls[-1]['etag'] is None
    assert client.post(path + '/refresh').json()['conflicts'] == 0
    assert calls[-1]['etag'] == '"etag"'
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(304, b'', None, None, url))
    assert client.post(path + '/refresh').json()['unchanged'] is True
    assert len(client.get('/api/v1/articles').json()) == 3


def test_changed_created_observation_requires_review_without_changing_selected_article(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = b'''<rss><channel><item><guid>new</guid><title>Original</title></item>
      <item><guid>new</guid><title>Alternative</title></item></channel></rss>'''
    assert client.post(path + '/refresh').json()['conflicts'] == 2
    conflict = next(c for c in client.get(path + '/conflicts').json()['items'] if c['snapshot']['item']['title'] == 'Original')
    created = client.post(path + '/conflicts/' + conflict['id'] + '/create-article',
                          json={'expected_state': 'pending'}).json()
    assert client.post('/api/v1/articles/' + created['article_id'] + '/decision', json={'decision': 'selected'}).status_code == 200
    before = client.get('/api/v1/articles', params={'article_id': created['article_id']}).json()
    current['body'] = current['body'].replace(b'Original', b'Changed')
    result = client.post(path + '/refresh').json()
    assert result['conflicts'] == 2 and result['updated'] == 0
    assert client.get('/api/v1/articles', params={'article_id': created['article_id']}).json() == before
    assert any(c['snapshot']['item']['title'] == 'Changed' for c in client.get(path + '/conflicts').json()['items'])


def test_late_duplicate_identity_does_not_change_selected_article(setup):
    client, feed, current, _, _ = setup
    path = f"/api/v1/feeds/{feed['id']}"
    original = next(a for a in client.get('/api/v1/articles').json() if a['title'] == 'Prvni')
    assert client.post(f"/api/v1/articles/{original['id']}/decision", json={'decision': 'selected'}).status_code == 200
    selected = next(a for a in client.get('/api/v1/articles').json() if a['id'] == original['id'])
    other = b''.join(f'<item><guid>new-{i}</guid><title>Nová {i}</title></item>'.encode() for i in range(199))
    current['body'] = (b'<rss><channel>'
                       b'<item><guid>one</guid><title>Prvni</title><link>https://example.org/1</link></item>'
                       + other
                       + '<item><guid>one</guid><title>Kolize za dvoustou položkou</title></item>'.encode()
                       + b'</channel></rss>')
    result = client.post(path + '/refresh').json()
    assert (result['added'], result['updated'], result['conflicts']) == (199, 0, 2)
    assert client.get('/api/v1/articles', params={'article_id': original['id']}).json() == [selected]
    conflicts = client.get(path + '/conflicts').json()['items']
    assert {c['snapshot']['item']['title'] for c in conflicts} == {'Prvni', 'Kolize za dvoustou položkou'}


def test_thousand_distinct_articles_are_imported_and_pageable(setup):
    client, feed, current, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    current['body'] = (b'<rss><channel>' + b''.join(
        f'<item><guid>new-{i}</guid><title>Zprava {i}</title></item>'.encode() for i in range(1000))
        + b'</channel></rss>')
    result = client.post(path + '/refresh')
    assert result.status_code == 200
    assert result.json()['added'] == 1000 and result.json()['conflicts'] == 0
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT COUNT(*) FROM articles WHERE feed_id = ?', (feed['id'],)).fetchone()[0] == 1002
    pages = [client.get('/api/v1/articles', params={'feed_id': feed['id'], 'limit': 200, 'offset': offset}).json()
             for offset in range(0, 1200, 200)]
    assert sum(map(len, pages)) == 1002
    assert len({article['id'] for page in pages for article in page}) == 1002


def test_overlong_feed_fails_before_changing_articles_or_http_validators(setup):
    client, feed, current, _, database = setup
    path = f"/api/v1/feeds/{feed['id']}"
    before_articles = client.get('/api/v1/articles').json()
    with sqlite3.connect(database) as db:
        before_feed = db.execute('SELECT etag, last_modified, last_fetched_at FROM feeds WHERE id = ?', (feed['id'],)).fetchone()
    extra = b''.join(f'<item><guid>new-{i}</guid><title>Nová {i}</title></item>'.encode() for i in range(1000))
    current['body'] = (b'<rss><channel><item><guid>one</guid><title>Zmenena</title></item>'
                       + extra + b'</channel></rss>')
    response = client.post(path + '/refresh')
    assert response.status_code == 502
    assert 'více než 1000 různých položek' in response.json()['detail']
    assert client.get('/api/v1/articles').json() == before_articles
    assert client.get(path + '/conflicts').json()['items'] == []
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT etag, last_modified, last_fetched_at FROM feeds WHERE id = ?', (feed['id'],)).fetchone() == before_feed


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
