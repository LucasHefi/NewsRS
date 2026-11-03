from previous_schema import remove_feed_assignment_schema

import sqlite3

from fastapi.testclient import TestClient

from newsrs import backup_bundle
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse


def test_old_backup_and_database_get_unknown_conflict_status(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    database = tmp_path / 'newsrs.sqlite3'
    upgrade_database(database)
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Původní', 'url': 'https://example.org/feed'}).json()
    with sqlite3.connect(database) as db:
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_conflicts')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute("UPDATE alembic_version SET version_num='0022_visual_overlays'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0022_visual_overlays')
    archive = tmp_path / 'old22.zip'
    backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored22'
    backup_bundle.restore_backup(archive, restored)
    upgrade_database(database)
    for path in (database, restored / 'newsrs.sqlite3'):
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT title,last_refresh_conflicts FROM feeds WHERE id=?', (feed['id'],)).fetchone() == ('Původní', None)
            assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)


def test_new_backup_preserves_conflict_status(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    database = tmp_path / 'newsrs.sqlite3'
    upgrade_database(database)
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zdroj', 'url': 'https://example.org/feed'}).json()
    with sqlite3.connect(database) as db:
        db.execute('UPDATE feeds SET last_refresh_conflicts=3 WHERE id=?', (feed['id'],))
    archive = tmp_path / 'new.zip'
    backup_bundle.create_backup(tmp_path, archive)
    restored = tmp_path / 'restored'
    backup_bundle.restore_backup(archive, restored)
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT last_refresh_conflicts FROM feeds WHERE id=?', (feed['id'],)).fetchone() == (3,)


def test_0025_upgrade_preserves_skipped_conflict_and_allows_new_assignments(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    database = tmp_path / 'newsrs.sqlite3'
    upgrade_database(database)
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zdroj', 'url': 'https://example.org/feed'}).json()
    body = {'data': b'''<rss><channel><item><guid>one</guid><title>Prvni</title>
             <link>https://example.org/1</link></item><item><guid>two</guid><title>Druha</title>
             <link>https://example.org/2</link></item></channel></rss>'''}
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body['data'], None, None, url))
    path = '/api/v1/feeds/' + feed['id']
    assert client.post(path + '/refresh').json()['added'] == 2
    body['data'] = b'<rss><channel><item><guid>one</guid><title>Novy</title><link>https://example.org/2</link></item></channel></rss>'
    assert client.post(path + '/refresh').json()['conflicts'] == 1
    conflict = client.get(path + '/conflicts').json()['items'][0]
    assert client.post(path + '/conflicts/' + conflict['id'] + '/decision',
                       json={'action': 'skip', 'expected_state': 'pending'}).status_code == 200
    with sqlite3.connect(database) as db:
        remove_feed_assignment_schema(db)
        db.execute("UPDATE alembic_version SET version_num='0025_job_retries'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0025_job_retries')
    archive = tmp_path / 'old25.zip'
    backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored25'
    backup_bundle.restore_backup(archive, restored)
    upgrade_database(database)
    for source in (tmp_path, restored):
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(source))
        assert client.get(path + '/conflicts?state=skipped').json()['items'][0]['id'] == conflict['id']
        with sqlite3.connect(source / 'newsrs.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM feed_conflict_assignments').fetchone() == (0,)
            assert db.execute('SELECT action FROM feed_conflict_decisions').fetchone() == ('skip',)
            assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)
        conflict_path = path + '/conflicts/' + conflict['id']
        assert client.post(conflict_path + '/decision', json={'action': 'reopen', 'expected_state': 'skipped'}).status_code == 200
        assert client.post(path + '/refresh').json()['conflicts'] == 1
        candidate = conflict['snapshot']['candidates'][0]
        assert client.post(conflict_path + '/assign', json={'article_id': candidate['id'],
                           'expected_revision_id': candidate['revision_id']}).status_code == 200


def test_0023_backup_upgrades_without_fabricating_observations(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    database = tmp_path / 'newsrs.sqlite3'
    upgrade_database(database)
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Původní', 'url': 'https://example.org/feed'}).json()
    with sqlite3.connect(database) as db:
        db.execute('UPDATE feeds SET last_refresh_conflicts=2 WHERE id=?', (feed['id'],))
        db.execute('ALTER TABLE feeds DROP COLUMN last_refresh_batch')
        db.execute('DROP TABLE feed_conflict_decisions')
        remove_feed_assignment_schema(db)
        db.execute('DROP TABLE feed_conflict_records')
        db.execute('DROP INDEX uq_generation_jobs_retry_of')
        db.execute('ALTER TABLE generation_jobs DROP COLUMN retry_of_job_id')
        db.execute("UPDATE alembic_version SET version_num='0023_feed_conflicts'")
    latest = backup_bundle.SCHEMA
    monkeypatch.setattr(backup_bundle, 'SCHEMA', '0023_feed_conflicts')
    archive = tmp_path / 'old23.zip'
    backup_bundle.create_backup(tmp_path, archive)
    monkeypatch.setattr(backup_bundle, 'SCHEMA', latest)
    restored = tmp_path / 'restored23'
    backup_bundle.restore_backup(archive, restored)
    upgrade_database(database)
    for path in (database, restored / 'newsrs.sqlite3'):
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT last_refresh_conflicts FROM feeds WHERE id=?', (feed['id'],)).fetchone() == (2,)
            assert db.execute('SELECT count(*) FROM feed_conflict_records').fetchone() == (0,)
            assert db.execute('SELECT version_num FROM alembic_version').fetchone() == (latest,)
