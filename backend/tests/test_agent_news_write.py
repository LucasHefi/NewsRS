from concurrent.futures import ThreadPoolExecutor
import sqlite3

from fastapi.testclient import TestClient
import pytest

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse
from test_agent_audio_api import client, auth

READ = 'n' * 43
WRITE = 'w' * 43
OTHER = 'x' * 43


def seed(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_WRITE_TOKEN', WRITE)
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    ordinary = TestClient(app)
    feed = ordinary.post('/api/v1/feeds', json={'title': 'Zprávy', 'url': 'https://example.org/rss'}).json()
    body = [b'<rss><channel><item><guid>id-1</guid><title>Prvni</title></item></channel></rss>']
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body[0], None, None, url))
    assert ordinary.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    article = ordinary.get('/api/v1/articles').json()[0]
    return ordinary, client(), feed, article, body


def test_agent_decision_scope_provenance_and_backup(tmp_path, monkeypatch):
    ordinary, api, feed, article, body = seed(tmp_path, monkeypatch)
    endpoint = f"/api/v1/articles/{article['id']}"
    context_url = endpoint + '/decision-context'; decision_url = endpoint + '/decision'
    decision = {'decision': 'selected', 'expected_revision_id': article['current_revision_id'], 'expected_sequence': 0}
    assert api.get(context_url, headers=auth(WRITE)).status_code == 403
    assert api.post(decision_url, headers=auth(READ), json=decision).status_code == 403
    assert api.post(decision_url, json=decision).status_code == 401
    assert api.post(decision_url, headers=auth(OTHER), json=decision).status_code == 401
    assert api.post(decision_url, headers={**auth(WRITE), 'Origin': 'http://127.0.0.1'}, json=decision).status_code == 403
    assert api.post(decision_url, headers={**auth(WRITE), 'X-Forwarded-For': '127.0.0.1'}, json=decision).status_code == 403
    assert client('192.0.2.1').post(decision_url, headers=auth(WRITE), json=decision).status_code == 403
    assert api.post(decision_url, headers=auth(WRITE), json={**decision, 'expected_sequence': True}).status_code == 422
    assert api.post(decision_url, headers=auth(WRITE), json={**decision, 'expected_revision_id': '../bad'}).status_code == 422
    assert api.post(decision_url, headers=auth(WRITE), json={**decision, 'extra': WRITE}).status_code == 422
    monkeypatch.delenv('NEWSRS_AGENT_NEWS_WRITE_TOKEN')
    assert api.post(decision_url, headers=auth(WRITE), json=decision).status_code == 503
    assert api.get(context_url, headers=auth(READ)).status_code == 200
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_WRITE_TOKEN', READ)
    assert api.get(context_url, headers=auth(READ)).status_code == 503
    assert api.post(decision_url, headers=auth(READ), json=decision).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_NEWS_WRITE_TOKEN', WRITE)
    initial = api.get(context_url, headers=auth(READ)).json()
    assert initial['revision_id'] == decision['expected_revision_id'] and initial['sequence'] == 0 and initial['origin'] is None
    result = api.post(decision_url, headers=auth(WRITE), json=decision)
    assert result.status_code == 200 and result.headers['cache-control'] == 'private, no-store'
    assert result.json()['changed'] is True and result.json()['context']['origin'] == 'agent'
    assert WRITE not in result.text and READ not in result.text
    assert api.post(decision_url, headers=auth(WRITE), json=decision).status_code == 409
    same = {**decision, 'expected_sequence': 1}
    assert api.post(decision_url, headers=auth(WRITE), json=same).json()['changed'] is False
    assert ordinary.get(endpoint + '/history').json()['decisions'][-1]['origin'] == 'agent'
    assert ordinary.get('/api/v1/articles').json()[0]['decision_origin'] == 'agent'
    assert any(e['action'] == 'agent_selected' for e in ordinary.get('/api/v1/activity?category=article').json()['events'])
    archive = tmp_path / 'news.zip'; create_backup(tmp_path, archive)
    target = tmp_path / 'restored'; restore_backup(archive, target)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(target))
    assert api.get(context_url, headers=auth(READ)).json()['origin'] == 'agent'
    assert ordinary.get(endpoint + '/history').json()['decisions'][-1]['origin'] == 'agent'
    # User confirmation produces a new decision and retains the earlier agent provenance.
    assert ordinary.post(endpoint + '/decision', json={'decision': 'selected'}).json()['decision_origin'] == 'manual'
    assert [d['origin'] for d in ordinary.get(endpoint + '/history').json()['decisions']] == ['agent', 'manual']
    assert api.post(decision_url, headers=auth(WRITE), json=same).status_code == 409
    body[0] = b'<rss><channel><item><guid>id-1</guid><title>Zmenena</title></item></channel></rss>'
    assert ordinary.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    context = api.get(context_url, headers=auth(READ)).json()
    assert context['stale'] and context['revision_id'] != decision['expected_revision_id']
    assert api.post(decision_url, headers=auth(WRITE), json={**decision, 'expected_sequence': 2}).status_code == 409
    assert api.post(decision_url, headers=auth(WRITE), json={**decision, 'expected_sequence': 2, 'expected_revision_id': context['revision_id']}).json()['context']['origin'] == 'agent'


def test_agent_race_and_rollback(tmp_path, monkeypatch):
    ordinary, api, _, article, _ = seed(tmp_path, monkeypatch)
    endpoint = f"/api/v1/articles/{article['id']}/decision"
    payload = {'expected_revision_id': article['current_revision_id'], 'expected_sequence': 0}
    def decide(action):
        return api.post(endpoint, headers=auth(WRITE), json={**payload, 'decision': action}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(decide, ['selected', 'rejected'])) == [200, 409]
    history = ordinary.get(f"/api/v1/articles/{article['id']}/history").json()['decisions']
    assert len(history) == 1 and history[0]['origin'] == 'agent'
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute("CREATE TRIGGER fail_agent BEFORE INSERT ON article_agent_decisions BEGIN SELECT RAISE(ABORT, 'fail'); END")
    failure_client = TestClient(api.app, base_url='http://127.0.0.1:18766', client=('127.0.0.1', 1234), raise_server_exceptions=False)
    assert failure_client.post(endpoint, headers=auth(WRITE), json={**payload, 'expected_sequence': 1, 'decision': 'deferred'}).status_code == 500
    assert len(ordinary.get(f"/api/v1/articles/{article['id']}/history").json()['decisions']) == 1
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM article_agent_decisions').fetchone()[0] == 1


def test_agent_provenance_migration_and_legacy_restore(tmp_path, monkeypatch):
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from newsrs import migrate
    from newsrs.db import create_sqlite_engine

    ordinary, api, _, article, _ = seed(tmp_path, monkeypatch)
    path = tmp_path / 'newsrs.sqlite3'
    engine = create_sqlite_engine(path)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    def downgrade():
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
            command.downgrade(config, '0037_selection_rules')
    try:
        downgrade()
        archive = tmp_path / 'old.zip'; create_backup(tmp_path, archive, source_schema='0037_selection_rules')
        restored = tmp_path / 'old-restored'; restore_backup(archive, restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
        assert api.get(f"/api/v1/articles/{article['id']}/decision-context", headers=auth(READ)).json()['origin'] is None
        upgrade_database(path)
        monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
        payload = {'decision': 'selected', 'expected_revision_id': article['current_revision_id'], 'expected_sequence': 0}
        assert api.post(f"/api/v1/articles/{article['id']}/decision", headers=auth(WRITE), json=payload).status_code == 200
        with pytest.raises(RuntimeError, match='provenance'):
            downgrade()
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT count(*) FROM article_agent_decisions').fetchone()[0] == 1
            decision_id = db.execute('SELECT decision_id FROM article_agent_decisions').fetchone()[0]
            db.execute("INSERT INTO article_auto_selections VALUES (?,1,'[]',NULL,NULL)", (decision_id,))
        with pytest.raises(BackupError, match='Původ rozhodnutí'):
            create_backup(tmp_path, tmp_path / 'invalid.zip')
    finally:
        engine.dispose()
