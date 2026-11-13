from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse
from test_agent_audio_api import auth, client

READ = 'l' * 43
WRITE = 'w' * 43
OTHER = 'x' * 43


def seed(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_TOKEN', READ)
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_WRITE_TOKEN', WRITE)
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    ordinary = TestClient(app)
    feed = ordinary.post('/api/v1/feeds', json={'title': 'Zkušební zdroj', 'url': 'https://example.org/rss'}).json()
    xml = [b'<rss><channel><item><guid>1</guid><title>Prvni</title></item><item><guid>2</guid><title>Druhy</title></item></channel></rss>']
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml[0], None, None, url))
    assert ordinary.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    articles = ordinary.get('/api/v1/articles').json()
    for article in articles:
        assert ordinary.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}).status_code == 200
    return ordinary, client(), feed, articles, xml


def payload(articles):
    first, second = articles
    return {'request_key': str(uuid4()), 'article_id': first['id'], 'article_revision_id': first['current_revision_id'],
            'additional_sources': [{'article_id': second['id'], 'article_revision_id': second['current_revision_id']}],
            'title': 'Návrh od agenta', 'body': 'První sloka'}


def test_agent_lyric_filters_match_current_sources_before_pagination(tmp_path, monkeypatch):
    ordinary, api, _, articles, _ = seed(tmp_path, monkeypatch)
    first, second = articles
    def make(title, approve, additional=False):
        body = {'article_id': first['id'], 'article_revision_id': first['current_revision_id'],
                'title': title, 'body': 'Soukromý text'}
        if additional:
            body['additional_sources'] = [{'article_id': second['id'], 'article_revision_id': second['current_revision_id']}]
        result = ordinary.post('/api/v1/lyrics', json=body).json()
        if approve:
            assert ordinary.post(f"/api/v1/lyrics/{result['id']}/approval", json={'expected_revision_id': result['current']['id']}).status_code == 200
        return result['id']
    good = make('Hledaná píseň 100%', True)
    make('Hledaná píseň návrh', False)
    stale = make('Hledaná píseň s dalším zdrojem', True, True)
    assert ordinary.post(f"/api/v1/articles/{second['id']}/decision", json={'decision':'rejected'}).status_code == 200
    params = {'status':'approved','sources_current':'true','q':'Hledaná','limit':1}
    response = api.get('/api/v1/lyrics', headers=auth(READ), params=params)
    assert response.status_code == 200 and [item['id'] for item in response.json()] == [good]
    assert 'Soukromý text' not in response.text
    assert api.get('/api/v1/lyrics', headers=auth(READ), params={**params,'offset':1}).json() == []
    assert [item['id'] for item in api.get('/api/v1/lyrics', headers=auth(READ), params={'source_article_id':second['id']}).json()] == [stale]
    assert api.get('/api/v1/lyrics', headers=auth(READ), params={'q':'100_'}).json() == []
    assert api.get('/api/v1/lyrics', headers=auth(READ), params={'source_article_id':'invalid'}).status_code == 422
    assert api.get('/api/v1/lyrics', headers=auth(WRITE), params=params).status_code == 403


def test_agent_lyric_scopes_provenance_replay_and_backup(tmp_path, monkeypatch):
    ordinary, api, feed, articles, xml = seed(tmp_path, monkeypatch)
    data = payload(articles); endpoint = '/api/v1/lyrics'
    assert api.post(endpoint, headers=auth(READ), json=data).status_code == 403
    assert api.post(endpoint, json=data).status_code == 401
    assert api.post(endpoint, headers=auth(OTHER), json=data).status_code == 401
    assert api.post(endpoint, headers={**auth(WRITE), 'Origin':'http://127.0.0.1'}, json=data).status_code == 403
    assert api.post(endpoint, headers={**auth(WRITE), 'X-Forwarded-For':'127.0.0.1'}, json=data).status_code == 403
    assert client('192.0.2.1').post(endpoint, headers=auth(WRITE), json=data).status_code == 403
    bad = api.post(endpoint, headers=auth(WRITE), json={**data, 'title':WRITE, 'unexpected':WRITE})
    assert bad.status_code == 422 and WRITE not in bad.text
    assert api.post(endpoint, headers=auth(WRITE), json={**data, 'request_key':'bad'}).status_code == 422
    monkeypatch.delenv('NEWSRS_AGENT_LYRICS_WRITE_TOKEN')
    assert api.post(endpoint, headers=auth(WRITE), json=data).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_WRITE_TOKEN', READ)
    assert api.get(endpoint, headers=auth(READ)).status_code == 503
    monkeypatch.setenv('NEWSRS_AGENT_LYRICS_WRITE_TOKEN', WRITE)
    first = api.post(endpoint, headers=auth(WRITE), json=data)
    assert first.status_code == 200 and first.headers['cache-control'] == 'private, no-store'
    result = first.json(); identifier = result['document_id']; original = result['original_revision_id']
    receipt_url = '/api/v1/lyric-creation-receipts/' + data['request_key']
    receipt = {'request_key': data['request_key'], 'document_id': identifier, 'original_revision_id': original}
    assert api.get(receipt_url, headers=auth(READ)).json() == receipt
    assert api.get(receipt_url, headers=auth(WRITE)).status_code == 403
    assert api.get('/api/v1/lyric-creation-receipts/invalid', headers=auth(READ)).status_code == 422
    assert api.get('/api/v1/lyric-creation-receipts/' + str(uuid4()), headers=auth(READ)).status_code == 404
    assert result['created'] and result['original_revision_id'] == original
    assert set(result) == {'created','document_id','original_revision_id','current_revision_id'}
    lyric = api.get(f'{endpoint}/{identifier}', headers=auth(READ)).json()
    assert lyric['origin'] == 'agent' and lyric['current']['editor'] == 'agent' and lyric['current']['status'] == 'draft'
    assert len(lyric['sources']) == 2 and lyric['sources_current']
    assert not api.post(endpoint, headers=auth(WRITE), json=data).json()['created']
    assert api.post(endpoint, headers=auth(WRITE), json={**data,'body':'Jiný obsah'}).status_code == 409
    assert api.get(f'{endpoint}/{identifier}', headers=auth(WRITE)).status_code == 403
    assert api.get(f'{endpoint}/{identifier}', headers=auth(READ)).json()['origin'] == 'agent'
    edit_url = f'{endpoint}/{identifier}/revisions'
    edit = {'expected_revision_id':original,'title':'Upravený text','body':'Druhá sloka'}
    changed = api.post(edit_url, headers=auth(WRITE), json=edit).json()
    assert changed['changed'] and set(changed) == {'changed','document_id','revision_id','status'}
    updated = changed['revision_id']
    assert api.get(receipt_url, headers=auth(READ)).json() == receipt
    assert api.get(f'{endpoint}/{identifier}', headers=auth(READ)).json()['current']['editor'] == 'agent'
    assert api.post(edit_url, headers=auth(WRITE), json=edit).status_code == 409
    unchanged = api.post(edit_url, headers=auth(WRITE), json={**edit,'expected_revision_id':updated}).json()
    assert not unchanged['changed'] and unchanged['revision_id'] == updated
    replay = api.post(endpoint, headers=auth(WRITE), json=data).json()
    assert not replay['created'] and replay['original_revision_id'] == original and replay['current_revision_id'] == updated
    approved = ordinary.post(f'{endpoint}/{identifier}/approval', json={'expected_revision_id':updated}).json()
    assert approved['current']['status'] == 'approved' and approved['current']['editor'] == 'unknown'
    fresh = api.post(edit_url, headers=auth(WRITE), json={'expected_revision_id':approved['current']['id'],
                                                         'title':'Upravený text','body':'Třetí sloka'}).json()
    assert fresh['status'] == 'draft' and api.get(f'{endpoint}/{identifier}', headers=auth(READ)).json()['current']['editor'] == 'agent'
    history = ordinary.get(edit_url).json()
    assert [row['editor'] for row in history] == ['agent','unknown','agent','agent']
    page = api.get(edit_url, headers=auth(READ), params={'limit':2,'offset':1}).json()
    assert [row['id'] for row in page] == [row['id'] for row in history[1:3]]
    archive = tmp_path / 'lyrics.zip'; create_backup(tmp_path, archive)
    target = tmp_path / 'restored'; restore_backup(archive, target)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(target))
    assert api.get(receipt_url, headers=auth(READ)).json() == receipt
    assert [row['editor'] for row in ordinary.get(edit_url).json()] == ['agent','unknown','agent','agent']
    assert not api.post(endpoint, headers=auth(WRITE), json=data).json()['created']
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Zmena</title></item><item><guid>2</guid><title>Druhy</title></item></channel></rss>'
    assert ordinary.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    changed_articles = ordinary.get('/api/v1/articles').json()
    stale_id = next(a['id'] for a in changed_articles if a['title'] == 'Zmena')
    if data['article_id'] == stale_id or data['additional_sources'][0]['article_id'] == stale_id:
        assert api.post(endpoint, headers=auth(WRITE), json={**data,'request_key':str(uuid4())}).status_code == 409
        assert not api.post(endpoint, headers=auth(WRITE), json=data).json()['created']


def test_agent_lyric_concurrency_and_atomic_rollback(tmp_path, monkeypatch):
    ordinary, api, _, articles, _ = seed(tmp_path, monkeypatch)
    data = payload(articles)
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _: api.post('/api/v1/lyrics', headers=auth(WRITE), json=data), range(2)))
    assert all(r.status_code == 200 for r in replies)
    assert sorted(r.json()['created'] for r in replies) == [False, True]
    assert len({r.json()['document_id'] for r in replies}) == 1
    lyric = api.get(f"/api/v1/lyrics/{replies[0].json()['document_id']}", headers=auth(READ)).json()
    url = f"/api/v1/lyrics/{lyric['id']}/revisions"
    def change(body):
        return api.post(url, headers=auth(WRITE), json={'expected_revision_id':lyric['current']['id'],'title':'Návrh','body':body}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(change, ['První změna','Druhá změna'])) == [200,409]
    assert len(ordinary.get(url).json()) == 2
    with sqlite3.connect(tmp_path / 'newsrs.sqlite3') as db:
        db.execute("CREATE TRIGGER fail_agent_lyric BEFORE INSERT ON lyric_agent_revisions BEGIN SELECT RAISE(ABORT,'fail'); END")
    failure = TestClient(api.app, base_url='http://127.0.0.1:18766', client=('127.0.0.1',1234), raise_server_exceptions=False)
    current = ordinary.get(f"/api/v1/lyrics/{lyric['id']}").json()['current']['id']
    assert failure.post(url, headers=auth(WRITE), json={'expected_revision_id':current,'title':'Návrh','body':'Selhání'}).status_code == 500
    assert failure.post('/api/v1/lyrics', headers=auth(WRITE), json=payload(articles)).status_code == 500
    assert len(ordinary.get(url).json()) == 2 and len(ordinary.get('/api/v1/lyrics').json()) == 1


def test_agent_edit_of_manual_text_keeps_document_origin_and_previous_approval(tmp_path, monkeypatch):
    ordinary, api, _, articles, _ = seed(tmp_path, monkeypatch)
    article = articles[0]
    made = ordinary.post('/api/v1/lyrics', json={'article_id':article['id'], 'article_revision_id':article['current_revision_id'],
                                                 'title':'Ruční text','body':'Původní sloka'}).json()
    approved = ordinary.post(f"/api/v1/lyrics/{made['id']}/approval", json={'expected_revision_id':made['current']['id']}).json()
    result = api.post(f"/api/v1/lyrics/{made['id']}/revisions", headers=auth(WRITE),
                      json={'expected_revision_id':approved['current']['id'],'title':'Ruční text','body':'Agentní úprava'}).json()
    assert result['changed'] and result['status'] == 'draft'
    detail = ordinary.get(f"/api/v1/lyrics/{made['id']}").json()
    assert detail['origin'] == 'manual' and detail['current']['editor'] == 'agent'
    history = ordinary.get(f"/api/v1/lyrics/{made['id']}/revisions").json()
    assert [(row['status'],row['editor']) for row in history] == [('draft','agent'),('approved','unknown'),('draft','unknown')]


def test_agent_lyric_old_backup_and_downgrade_provenance(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from newsrs import migrate
    from newsrs.db import create_sqlite_engine

    ordinary, api, _, articles, _ = seed(tmp_path, monkeypatch)
    path = tmp_path / 'newsrs.sqlite3'; engine = create_sqlite_engine(path)
    config = Config(); config.set_main_option('script_location', str(Path(migrate.__file__).parent / 'migrations'))
    def downgrade():
        with engine.begin() as connection:
            connection.exec_driver_sql('BEGIN IMMEDIATE'); config.attributes['connection'] = connection
            command.downgrade(config, '0044_alert_history')
    try:
        downgrade()
        archive = tmp_path / 'old.zip'; create_backup(tmp_path, archive, source_schema='0044_alert_history')
        restored = tmp_path / 'restored-old'; restore_backup(archive, restored)
        upgrade_database(path)
        assert api.post('/api/v1/lyrics', headers=auth(WRITE), json=payload(articles)).status_code == 200
        with pytest.raises(RuntimeError, match='provenance'): downgrade()
        with sqlite3.connect(path) as db:
            db.execute("UPDATE lyric_agent_revisions SET request_sha256='invalid'")
        with pytest.raises(BackupError, match='Původ textu agenta'): create_backup(tmp_path, tmp_path / 'invalid.zip')
    finally:
        engine.dispose()
