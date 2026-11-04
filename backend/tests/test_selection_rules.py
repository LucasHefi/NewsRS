from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import sqlite3

import pytest
from fastapi.testclient import TestClient

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse


def item(guid, title, when=None):
    date = f'<pubDate>{format_datetime(when)}</pubDate>' if when else ''
    return f'<item><guid>{guid}</guid><title>{title}</title>{date}</item>'


def test_selection_provenance_concurrency_and_backup(tmp_path, monkeypatch):
    data = tmp_path / 'data'; data.mkdir()
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(data))
    upgrade_database(data / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zdroj', 'url': 'https://example.org/rss'}).json()
    base = f"/api/v1/feeds/{feed['id']}"
    rule_path = base + '/selection-rule'
    assert client.get(rule_path).json() == {'enabled': False, 'terms': [], 'max_age_hours': 24, 'revision': 0, 'updated_at': None}
    now = datetime.now(timezone.utc) - timedelta(minutes=1)
    entries = [item('1', 'Starší vložená zpráva', now)]
    def fetch(url, **kwargs):
        return FeedResponse(200, ('<rss><channel>' + ''.join(entries) + '</channel></rss>').encode(), None, None, url)
    monkeypatch.setattr('newsrs.refresh.fetch_feed', fetch)
    assert client.post(base + '/refresh').json()['auto_selected'] == 0
    previous = client.get('/api/v1/articles').json()[0]
    assert previous['decision'] is None
    params = {'enabled': True, 'terms': ['Česko', 'Energetika'], 'max_age_hours': 24, 'expected_revision': 0}
    assert client.put(rule_path, json={**params, 'terms': ['Česko', 'čESKO']}).status_code == 422
    assert client.put(rule_path, json={**params, 'enabled': 1}).status_code == 422
    assert client.put(rule_path, json={**params, 'max_age_hours': 721}).status_code == 422
    first = client.put(rule_path, json=params)
    assert first.status_code == 200 and first.json()['revision'] == 1
    assert client.put(rule_path, json=params).status_code == 409
    assert client.get('/api/v1/articles').json()[0]['decision'] is None  # never retroactive
    entries.extend([item('2', 'ČESKO a vítr', now), item('3', 'Sport', now),
                    item('4', 'Česko včera', now - timedelta(hours=25)),
                    item('5', 'Česko bez data'), item('6', 'Česko zítra', now + timedelta(days=1))])
    result = client.post(base + '/refresh').json()
    assert result['added'] == 5 and result['auto_selected'] == 1
    articles = {article['title']: article for article in client.get('/api/v1/articles').json()}
    chosen = articles['ČESKO a vítr']
    assert chosen['decision'] == 'selected' and chosen['decision_origin'] == 'automatic'
    assert all(article['decision'] is None for title, article in articles.items() if title != 'ČESKO a vítr')
    history_path = f"/api/v1/articles/{chosen['id']}/history"
    automatic = client.get(history_path).json()['decisions'][0]
    assert (automatic['origin'], automatic['terms'], automatic['matched_term'], automatic['max_age_hours'], automatic['rule_revision']) == ('automatic', ['Česko', 'Energetika'], 'Česko', 24, 1)
    assert client.post(base + '/refresh').json()['auto_selected'] == 0
    changed = {**params, 'terms': [], 'expected_revision': 1}
    assert client.put(rule_path, json=changed).json()['revision'] == 2
    assert client.get(history_path).json()['decisions'][0] == automatic
    manual = client.post(f"/api/v1/articles/{chosen['id']}/decision", json={'decision': 'selected'}).json()
    assert manual['decision_origin'] == 'manual'
    assert client.get(history_path).json()['decisions'][-1]['origin'] == 'manual'
    assert client.post(f"/api/v1/articles/{chosen['id']}/decision", json={'decision': 'selected'}).status_code == 200
    assert len(client.get(history_path).json()['decisions']) == 2
    entries[1] = item('2', 'ČESKO změněná zpráva', now)
    outcome = client.post(base + '/refresh').json()
    assert outcome['auto_selected'] == 0 and outcome['selections_stale'] == 1
    assert client.get(f"/api/v1/articles?article_id={chosen['id']}").json()[0]['decision_stale'] is True
    entries.extend([item('7', 'První sporná podoba', now), item('7', 'Druhá sporná podoba', now)])
    conflict = client.post(base + '/refresh').json()
    assert conflict['conflicts'] == 2 and conflict['auto_selected'] == 0
    assert not any('sporná podoba' in article['title'] for article in client.get('/api/v1/articles').json())

    archive = tmp_path / 'backup.zip'
    create_backup(data, archive)
    restored = tmp_path / 'restored'
    restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    assert client.get(rule_path).json()['revision'] == 2
    assert client.get(history_path).json()['decisions'][0] == automatic
    # A syntactically valid database with an invalid historical rule must not be backed up.
    with sqlite3.connect(restored / 'newsrs.sqlite3') as db:
        db.execute("UPDATE article_auto_selections SET matched_term='cizí výraz'")
    with pytest.raises(BackupError):
        create_backup(restored, tmp_path / 'invalid.zip')


def test_selection_uses_rule_saved_during_fetch_and_rolls_back_on_failure(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    path = tmp_path / 'newsrs.sqlite3'; upgrade_database(path)
    client = TestClient(app, raise_server_exceptions=False)
    feed = client.post('/api/v1/feeds', json={'title': 'Zdroj', 'url': 'https://example.org/rss'}).json()
    base = f"/api/v1/feeds/{feed['id']}"
    def fetch(url, **kwargs):
        response = client.put(base + '/selection-rule', json={'enabled': True, 'terms': [], 'max_age_hours': None, 'expected_revision': 0})
        assert response.status_code == 200
        return FeedResponse(200, b'<rss><channel><item><guid>new</guid><title>Novinka</title></item></channel></rss>', None, None, url)
    monkeypatch.setattr('newsrs.refresh.fetch_feed', fetch)
    result = client.post(base + '/refresh')
    assert result.status_code == 200 and result.json()['auto_selected'] == 1
    article = client.get('/api/v1/articles').json()[0]
    assert article['decision_origin'] == 'automatic'
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER fail_selection BEFORE INSERT ON article_auto_selections BEGIN SELECT RAISE(ABORT, 'failure'); END")
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kwargs:
        FeedResponse(200, b'<rss><channel><item><guid>next</guid><title>Dalsi</title></item></channel></rss>', None, None, url))
    assert client.post(base + '/refresh').status_code == 500
    assert [value['title'] for value in client.get('/api/v1/articles').json()] == ['Novinka']
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT count(*) FROM article_auto_selections').fetchone()[0] == 1
        db.execute('DROP TRIGGER fail_selection')
    # The scheduled refresh takes the same selection path as the manual action.
    assert client.patch(base, json={'refresh_interval_minutes': 5}).status_code == 200
    with sqlite3.connect(path) as db:
        db.execute("UPDATE feeds SET next_refresh_at='2000-01-01T00:00:00.000000Z' WHERE id=?", (feed['id'],))
    from newsrs.feed_scheduler import run_one
    assert run_one(path) is True
    articles = {value['title']: value for value in client.get('/api/v1/articles').json()}
    assert articles['Dalsi']['decision_origin'] == 'automatic'


def test_old_backup_upgrades_and_downgrade_preserves_rules(tmp_path, monkeypatch):
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from newsrs import migrate
    from newsrs.db import create_sqlite_engine

    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    path = tmp_path / 'newsrs.sqlite3'; upgrade_database(path)
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Starý zdroj', 'url': 'https://example.org/rss'}).json()
    rule_path = f"/api/v1/feeds/{feed['id']}/selection-rule"
    engine = create_sqlite_engine(path)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    def downgrade():
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
            command.downgrade(config, '0036_vst3_settings')
    try:
        assert client.put(rule_path, json={'enabled': False, 'terms': [], 'max_age_hours': None, 'expected_revision': 0}).status_code == 200
        with pytest.raises(RuntimeError, match='discard'):
            downgrade()
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT count(*) FROM feed_selection_rules').fetchone()[0] == 1
            db.execute('DELETE FROM feed_selection_rules')
        downgrade()
        archive = tmp_path / 'old.zip'
        create_backup(tmp_path, archive, source_schema='0036_vst3_settings')
        restored = tmp_path / 'restored-old'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert client.get(rule_path).json()['enabled'] is False
        assert client.get(rule_path).json()['revision'] == 0
        upgrade_database(path)
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT count(*) FROM feed_selection_rules').fetchone()[0] == 0
    finally:
        engine.dispose()
