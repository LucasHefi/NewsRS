import sqlite3

import pytest
from fastapi.testclient import TestClient

from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.rss_fetch import FeedResponse


def test_removed_source_link_invalidates_dependent_text_and_playlist(tmp_path, monkeypatch):
    from newsrs.job_queue import JobQueue, JobSpec
    from newsrs.db import create_sqlite_engine
    from test_playlist import make_track
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zdroj', 'url': 'https://example.org/feed'}).json()
    body = {'value': b'<rss><channel><item><guid>1</guid><title>Zprava</title><link>https://example.org/news</link></item></channel></rss>'}
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body['value'], None, None, url))
    path = f"/api/v1/feeds/{feed['id']}/refresh"
    assert client.post(path).status_code == 200
    article = client.get('/api/v1/articles').json()[0]
    assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}).status_code == 200
    doc = client.post('/api/v1/lyrics', json={'article_id': article['id'], 'article_revision_id': article['current_revision_id'], 'title': 'Text', 'body': 'Sloka'}).json()
    lyric = client.post(f"/api/v1/lyrics/{doc['id']}/approval", json={'expected_revision_id': doc['current']['id']}).json()
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        track = make_track(tmp_path, JobQueue(engine), JobSpec(lyric['current']['id'], 'yue2', 'model', 10, 42), 'removed-source-url')
        assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
        playlist = client.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()
        audio = f"/api/v1/playlist/entries/{playlist['entries'][0]['id']}/audio"
        assert client.get(audio).status_code == 200
        body['value'] = b'<rss><channel><item><guid>1</guid><title>Zprava</title></item></channel></rss>'
        assert client.post(path).json()['selections_stale'] == 1
        assert not client.get('/api/v1/lyrics').json()[0]['sources_current']
        assert not client.get('/api/v1/playlist').json()['entries'][0]['source_current']
        assert client.get(audio).status_code == 409
    finally:
        engine.dispose()


def _manual_multi_fixture(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Původní zdroj', 'url': 'https://example.org/rss'}).json()
    xml = b'<rss><channel><item><guid>1</guid><title>Prvni</title></item><item><guid>2</guid><title>Druhy</title></item></channel></rss>'
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, xml, None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    articles = client.get('/api/v1/articles').json()
    for article in articles:
        assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}).status_code == 200
    return client, feed, articles


def test_search_uses_current_approved_revision_before_pagination(tmp_path, monkeypatch):
    client, _, articles = _manual_multi_fixture(tmp_path, monkeypatch)
    article = articles[0]
    def create(title):
        response = client.post('/api/v1/lyrics', json={'article_id': article['id'],
            'article_revision_id': article['current_revision_id'], 'title': title, 'body': 'Sloka'})
        assert response.status_code == 201
        return response.json()
    first = create('Hledaná píseň 100%')
    approved = client.post(f"/api/v1/lyrics/{first['id']}/approval", json={'expected_revision_id': first['current']['id']}).json()
    for index in range(5):
        create(f'Nový návrh {index}')
    response = client.get('/api/v1/lyrics', params={'status': 'approved', 'q': '100%', 'limit': 1})
    assert response.status_code == 200 and [item['id'] for item in response.json()] == [first['id']]
    assert [item['id'] for item in client.get('/api/v1/lyrics', params={'status':'approved', 'q':'HLEDANÁ PÍSEŇ', 'limit':1}).json()] == [first['id']]
    assert client.get('/api/v1/lyrics', params={'status':'approved', 'q':'HLEDANA'}).json() == []
    assert client.get('/api/v1/lyrics', params={'status': 'approved', 'q': '100%', 'source_article_id': articles[1]['id']}).json() == []
    assert client.get('/api/v1/lyrics', params={'status': 'approved', 'q': '100_'}).json() == []
    assert client.get('/api/v1/lyrics', params={'status': 'draft', 'limit': 2, 'offset': 2}).json()
    edited = client.post(f"/api/v1/lyrics/{first['id']}/revisions", json={
        'expected_revision_id': approved['current']['id'], 'title': 'Přejmenovaný text', 'body': 'Další sloka'}).json()
    assert edited['current']['status'] == 'draft'
    assert client.get('/api/v1/lyrics', params={'status': 'approved', 'q': 'Hledaná'}).json() == []
    assert [item['id'] for item in client.get('/api/v1/lyrics', params={'status': 'draft', 'q': 'Přejmenovaný'}).json()] == [first['id']]
    assert client.get('/api/v1/lyrics', params={'status': 'invalid'}).status_code == 422


def test_current_sources_filter_before_pagination_preserves_revocation(tmp_path, monkeypatch):
    client, _, articles = _manual_multi_fixture(tmp_path, monkeypatch)
    primary, extra = articles
    def create(title, with_extra=False):
        payload = {'article_id': primary['id'], 'article_revision_id': primary['current_revision_id'],
                   'title': title, 'body': 'Sloka'}
        if with_extra:
            payload['additional_sources'] = [{'article_id': extra['id'], 'article_revision_id': extra['current_revision_id']}]
        lyric = client.post('/api/v1/lyrics', json=payload).json()
        approved = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id': lyric['current']['id']})
        assert approved.status_code == 200
        return lyric['id']
    current_ids = {create('Použitelný text jedna'), create('Použitelný text dva')}
    stale_ids = {create(f'Zastaralý text {index}', True) for index in range(50)}
    assert client.post(f"/api/v1/articles/{extra['id']}/decision", json={'decision': 'rejected'}).status_code == 200
    assert client.post(f"/api/v1/articles/{extra['id']}/decision", json={'decision': 'selected'}).status_code == 200
    assert len(client.get('/api/v1/lyrics', params={'status': 'approved'}).json()) == 52
    params = {'status': 'approved', 'sources_current': 'true', 'limit': 1}
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    statements = []
    def record(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement.lower())
    event.listen(Engine, 'before_cursor_execute', record)
    try:
        page1 = client.get('/api/v1/lyrics', params=params).json()
    finally:
        event.remove(Engine, 'before_cursor_execute', record)
    decision_queries = sum('from article_decisions' in statement for statement in statements)
    assert decision_queries < 20, f'{decision_queries} decision queries for repeated sources'
    page2 = client.get('/api/v1/lyrics', params={**params, 'offset': 1}).json()
    assert {page1[0]['id'], page2[0]['id']} == current_ids
    assert not ({item['id'] for item in page1 + page2} & stale_ids)
    assert client.get('/api/v1/lyrics', params={**params, 'offset': 2}).json() == []
    assert client.get('/api/v1/lyrics', params={**params, 'q': 'Zastaralý'}).json() == []
    assert all(item['sources_current'] for item in page1 + page2)
    refreshed_id = create('Po novém výběru', True)
    assert [item['id'] for item in client.get('/api/v1/lyrics', params={**params, 'q': 'Po novém výběru'}).json()] == [refreshed_id]
    assert client.get('/api/v1/lyrics', params={**params, 'q': 'Zastaralý'}).json() == []
    combined = client.get('/api/v1/lyrics', params={**params, 'limit': 10}).json()
    assert {item['id'] for item in combined} == current_ids | {refreshed_id}
    assert client.post(f"/api/v1/articles/{primary['id']}/decision", json={'decision': 'rejected'}).status_code == 200
    assert client.get('/api/v1/lyrics', params=params).json() == []
    assert client.post(f"/api/v1/articles/{primary['id']}/decision", json={'decision': 'selected'}).status_code == 200
    assert client.get('/api/v1/lyrics', params=params).json() == []


def test_filter_texts_by_primary_or_additional_source_including_history(tmp_path, monkeypatch):
    client, feed, articles = _manual_multi_fixture(tmp_path, monkeypatch)
    first, second = articles
    def source(article):
        return {'article_id': article['id'], 'article_revision_id': article['current_revision_id']}
    def create(article, title, extras=()):
        response = client.post('/api/v1/lyrics', json={**source(article), 'title': title, 'body': 'Sloka', 'additional_sources': list(extras)})
        assert response.status_code == 201
        return response.json()['id']
    first_id = create(first, 'Pouze první')
    second_id = create(second, 'Pouze druhá')
    both_id = create(first, 'Obě zprávy', [source(second)])
    first_url = '/api/v1/lyrics?source_article_id=' + first['id']
    second_url = '/api/v1/lyrics?source_article_id=' + second['id']
    for index in range(21):
        create(first, f'Další {index}')
    first_page = client.get(first_url + '&limit=20&offset=0').json()
    second_page = client.get(first_url + '&limit=20&offset=20').json()
    assert len(first_page) == 20 and len(second_page) == 3
    first_ids = [item['id'] for item in first_page + second_page]
    assert len(first_ids) == len(set(first_ids))
    assert first_id in first_ids and both_id in first_ids and second_id not in first_ids
    assert {item['id'] for item in client.get(second_url).json()} == {second_id, both_id}
    assert client.get('/api/v1/lyrics?source_article_id=unknown').json() == []
    assert client.get('/api/v1/lyrics?source_article_id=' + 'a' * 37).status_code == 422
    assert len(client.get('/api/v1/lyrics').json()) == 24

    changed = b'<rss><channel><item><guid>1</guid><title>Zmena 1</title></item><item><guid>2</guid><title>Zmena 2</title></item></channel></rss>'
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, changed, None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    historic = client.get(second_url).json()
    assert {item['id'] for item in historic} == {second_id, both_id}
    assert all(not item['sources_current'] for item in historic)


def test_manual_text_retains_all_sources_and_blocks_changed_extra(tmp_path, monkeypatch):
    from newsrs.job_queue import JobQueue, JobSpec
    from newsrs.db import create_sqlite_engine
    from test_playlist import make_track
    client, feed, articles = _manual_multi_fixture(tmp_path, monkeypatch)
    first, second = articles
    payload = {'article_id': first['id'], 'article_revision_id': first['current_revision_id'], 'title': 'Ruční text', 'body': 'První sloka',
               'additional_sources': [{'article_id': second['id'], 'article_revision_id': second['current_revision_id']}]}
    response = client.post('/api/v1/lyrics', json=payload)
    assert response.status_code == 201
    lyric = response.json()
    assert lyric['origin'] == 'manual' and lyric['sources_current']
    assert [item['article_revision_id'] for item in lyric['sources']] == [first['current_revision_id'], second['current_revision_id']]
    assert all(item['selection_decision_id'] for item in lyric['sources'])
    approved = client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id': lyric['current']['id']}).json()
    assert approved['current']['status'] == 'approved'
    queue = JobQueue(create_sqlite_engine(tmp_path / 'newsrs.sqlite3'))
    spec = JobSpec(approved['current']['id'], 'yue2', 'model', 10, 42)
    track = make_track(tmp_path, queue, spec, 'manual-multi-source')
    assert client.post(f'/api/v1/tracks/{track}/decisions', json={'decision': 'approved', 'expected_sequence': 0}).status_code == 201
    playlist = client.post('/api/v1/playlist/entries', json={'artifact_id': track, 'expected_revision': 0}).json()
    audio = f"/api/v1/playlist/entries/{playlist['entries'][0]['id']}/audio"
    assert client.get(audio).status_code == 200
    assert client.patch(f"/api/v1/feeds/{feed['id']}", json={'title': 'Přejmenovaný zdroj'}).status_code == 200
    assert client.post(f"/api/v1/articles/{second['id']}/decision", json={'decision': 'rejected'}).status_code == 200
    stored = client.get('/api/v1/lyrics').json()[0]
    assert not stored['sources_current'] and stored['sources'][0]['confirmed_current'] and not stored['sources'][1]['confirmed_current']
    assert all(item['feed_title'] == 'Původní zdroj' for item in stored['sources'])
    assert client.post(f"/api/v1/lyrics/{lyric['id']}/approval", json={'expected_revision_id': approved['current']['id']}).status_code == 409
    assert not client.get('/api/v1/playlist').json()['entries'][0]['source_current']
    assert client.get(audio).status_code == 409
    from newsrs.backup_bundle import create_backup, restore_backup
    archive = tmp_path / 'manual-sources.zip'
    create_backup(tmp_path, archive)
    restored = tmp_path / 'restored-manual'
    restore_backup(archive, restored)
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(restored))
    restored_lyric = client.get('/api/v1/lyrics').json()[0]
    assert restored_lyric['origin'] == 'manual' and not restored_lyric['sources_current']
    assert [item['article_revision_id'] for item in restored_lyric['sources']] == [first['current_revision_id'], second['current_revision_id']]
    assert client.get(audio).status_code == 409


@pytest.mark.parametrize('source_index,revocation',[(0,'rejected'),(0,'deferred'),(1,'rejected'),(1,'deferred')])
def test_reselect_does_not_reactivate_existing_lyric_or_track(tmp_path, monkeypatch, source_index, revocation):
    from newsrs.job_queue import JobQueue, JobSpec
    from newsrs.db import create_sqlite_engine
    from test_playlist import make_track
    client,_,articles=_manual_multi_fixture(tmp_path,monkeypatch)
    first,second=articles
    payload={'article_id':first['id'],'article_revision_id':first['current_revision_id'],'title':'Text','body':'Sloka',
             'additional_sources':[{'article_id':second['id'],'article_revision_id':second['current_revision_id']}]}
    doc=client.post('/api/v1/lyrics',json=payload).json()
    lyric=client.post(f"/api/v1/lyrics/{doc['id']}/approval",json={'expected_revision_id':doc['current']['id']}).json()
    queue=JobQueue(create_sqlite_engine(tmp_path/'newsrs.sqlite3'))
    track=make_track(tmp_path,queue,JobSpec(lyric['current']['id'],'yue2','model',10,42),'reselected-source')
    assert client.post(f'/api/v1/tracks/{track}/decisions',json={'decision':'approved','expected_sequence':0}).status_code==201
    playlist=client.post('/api/v1/playlist/entries',json={'artifact_id':track,'expected_revision':0}).json()
    audio=f"/api/v1/playlist/entries/{playlist['entries'][0]['id']}/audio"
    assert client.get(audio).status_code==200
    source=articles[source_index]
    assert client.post(f"/api/v1/articles/{source['id']}/decision",json={'decision':revocation}).status_code==200
    assert client.post(f"/api/v1/articles/{source['id']}/decision",json={'decision':'selected'}).status_code==200
    old=client.get('/api/v1/lyrics').json()[0]
    assert not old['sources_current'] and not old['sources'][source_index]['confirmed_current']
    assert not client.get('/api/v1/playlist').json()['entries'][0]['source_current'] and client.get(audio).status_code==409
    new=client.post('/api/v1/lyrics',json=payload)
    assert new.status_code==201 and new.json()['sources_current'] and new.json()['id']!=doc['id']
    if source_index==1 and revocation=='deferred':
        from newsrs.backup_bundle import create_backup,restore_backup
        archive=tmp_path/'reselection.zip';create_backup(tmp_path,archive)
        restored=tmp_path/'reselection-restored';restore_backup(archive,restored)
        monkeypatch.setenv('NEWSRS_DATA_DIR',str(restored))
        documents={item['id']:item for item in client.get('/api/v1/lyrics').json()}
        assert not documents[doc['id']]['sources_current'] and documents[new.json()['id']]['sources_current']
        assert client.get(audio).status_code==409


def test_selection_reconfirmed_without_revocation_preserves_existing_lyric(tmp_path,monkeypatch):
    from sqlalchemy.orm import Session
    from newsrs.db import create_sqlite_engine
    from newsrs.models import ArticleDecision
    client,_,articles=_manual_multi_fixture(tmp_path,monkeypatch)
    article=articles[0]
    doc=client.post('/api/v1/lyrics',json={'article_id':article['id'],'article_revision_id':article['current_revision_id'],'title':'Text','body':'Sloka'}).json()
    engine=create_sqlite_engine(tmp_path/'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            previous=session.get(ArticleDecision,doc['source']['selection_decision_id'])
            session.add(ArticleDecision(article_id=previous.article_id,revision_id=previous.revision_id,sequence=previous.sequence+1,decision='selected'))
            session.commit()
        current=client.get('/api/v1/lyrics').json()[0]
        assert current['sources_current'] and current['source']['confirmed_current']
    finally:engine.dispose()


def test_manual_text_rejects_invalid_extra_sources_atomically(tmp_path, monkeypatch):
    from uuid import uuid4
    client, _, articles = _manual_multi_fixture(tmp_path, monkeypatch)
    first, second = articles
    one = {'article_id': first['id'], 'article_revision_id': first['current_revision_id']}
    two = {'article_id': second['id'], 'article_revision_id': second['current_revision_id']}
    payload = {**one, 'title': 'Text', 'body': 'Sloka'}
    for extras in ([one], [two, two], [two] * 10):
        assert client.post('/api/v1/lyrics', json={**payload, 'additional_sources': extras}).status_code == 422
    assert client.post('/api/v1/lyrics', json={**payload, 'additional_sources': [{'article_id': second['id'], 'article_revision_id': first['current_revision_id']}]}).status_code == 422
    assert client.post('/api/v1/lyrics', json={**payload, 'additional_sources': [{'article_id': second['id'], 'article_revision_id': str(uuid4())}]}).status_code == 409
    assert client.post(f"/api/v1/articles/{second['id']}/decision", json={'decision': 'rejected'}).status_code == 200
    assert client.post('/api/v1/lyrics', json={**payload, 'additional_sources': [two]}).status_code == 409
    assert client.get('/api/v1/lyrics').json() == []


def test_manual_lyric_history_approval_and_source_change(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Původní zdroj", "url": "https://example.org/rss"}).json()
    xml = [b'<rss><channel><item><guid>1</guid><title>Prvni zneni</title><description>Souhrn</description></item></channel></rss>']
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml[0], None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    article = client.get("/api/v1/articles").json()[0]
    revision_id = article["current_revision_id"]
    payload = {"article_id": article["id"], "article_revision_id": revision_id, "title": "Píseň", "body": "První sloka"}
    assert client.post("/api/v1/lyrics", json=payload).status_code == 409
    assert client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"}).status_code == 200
    created = client.post("/api/v1/lyrics", json=payload)
    assert created.status_code == 201
    doc = created.json()
    assert doc["origin"] == "manual" and doc["source"]["article_revision_id"] == revision_id
    assert doc["source"]["selection_decision_id"]
    assert doc["source"]["confirmed_current"] and doc["current"]["status"] == "draft"
    path = f"/api/v1/lyrics/{doc['id']}"
    assert client.get(path).json()["current"]["id"] == doc["current"]["id"]
    assert client.get("/api/v1/lyrics/not-found").status_code == 404
    first_id = doc["current"]["id"]
    data = {"expected_revision_id": first_id, "title": "Píseň", "body": "Upravená sloka"}
    edited = client.post(f"{path}/revisions", json=data).json()
    assert edited["current"]["sequence"] == 2
    assert client.post(f"{path}/revisions", json=data).status_code == 409
    assert client.post(f"{path}/approval", json={"expected_revision_id": first_id}).status_code == 409
    approved = client.post(f"{path}/approval", json={"expected_revision_id": edited["current"]["id"]}).json()
    assert approved["current"]["status"] == "approved" and approved["current"]["sequence"] == 3
    assert client.get(path).json()["current"]["id"] == approved["current"]["id"]
    again = client.post(f"{path}/approval", json={"expected_revision_id": approved["current"]["id"]}).json()
    assert again["current"]["id"] == approved["current"]["id"]
    edited_again = client.post(f"{path}/revisions", json={"expected_revision_id": approved["current"]["id"],
                                                         "title": "Nový název", "body": "Upravená sloka"}).json()
    assert edited_again["current"]["status"] == "draft" and edited_again["current"]["sequence"] == 4
    assert [x["status"] for x in client.get(f"{path}/revisions").json()] == ["draft", "approved", "draft", "draft"]
    first_page = client.get(f"{path}/revisions", params={'limit': 2}).json()
    assert [row['sequence'] for row in first_page] == [4, 3]
    later = client.post(f"{path}/revisions", json={"expected_revision_id": edited_again['current']['id'],
                         "title": "Další znění", "body": "Nová sloka"}).json()
    older = client.get(f"{path}/revisions", params={'limit': 2, 'before': first_page[-1]['sequence']}).json()
    assert [row['sequence'] for row in older] == [2, 1]
    assert client.get(f"{path}/revisions", params={'limit': 0}).status_code == 422
    assert client.get(f"{path}/revisions", params={'before': 0}).status_code == 422
    assert client.patch(f"/api/v1/feeds/{feed['id']}", json={"title": "Přejmenovaný zdroj"}).status_code == 200
    xml[0] = b'<rss><channel><item><guid>1</guid><title>Druhe zneni</title></item></channel></rss>'
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    assert client.post("/api/v1/lyrics", json=payload).status_code == 409
    stored = client.get("/api/v1/lyrics").json()[0]
    assert not stored["source"]["confirmed_current"] and stored["source"]["title"] == "Prvni zneni"
    assert client.get(path).json()["sources_current"] is False
    assert stored["source"]["feed_title"] == "Původní zdroj" and stored["source"]["summary"] == "Souhrn"
    assert client.post(f"{path}/approval", json={"expected_revision_id": later['current']['id']}).status_code == 409


def test_source_revision_must_belong_to_selected_article(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/rss"}).json()
    xml = b'<rss><channel><item><guid>1</guid><title>Jeden</title></item><item><guid>2</guid><title>Dva</title></item></channel></rss>'
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml, None, None, url))
    client.post(f"/api/v1/feeds/{feed['id']}/refresh")
    articles = client.get("/api/v1/articles").json()
    for article in articles:
        client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"})
    payload = {"article_id": articles[0]["id"], "article_revision_id": articles[1]["current_revision_id"],
               "title": "Název", "body": "Sloka"}
    assert client.post("/api/v1/lyrics", json=payload).status_code == 409
    assert client.get("/api/v1/lyrics").json() == []


def test_database_rejects_decision_from_another_article(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    db = tmp_path / "newsrs.sqlite3"
    upgrade_database(db)
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/rss"}).json()
    xml = b'<rss><channel><item><guid>1</guid><title>Jeden</title></item><item><guid>2</guid><title>Dva</title></item></channel></rss>'
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(200, xml, None, None, url))
    client.post(f"/api/v1/feeds/{feed['id']}/refresh")
    articles = client.get("/api/v1/articles").json()
    for article in articles:
        client.post(f"/api/v1/articles/{article['id']}/decision", json={"decision": "selected"})
    with sqlite3.connect(db) as connection:
        other_decision = connection.execute("SELECT id FROM article_decisions WHERE revision_id = ?",
                                            (articles[1]["current_revision_id"],)).fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("INSERT INTO lyric_documents (id, article_revision_id, selection_decision_id, source_title, source_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("bad", articles[0]["current_revision_id"], other_decision, "Zdroj", "https://example.org", "2026-11-02T00:00:00Z"))
        correct_decision = connection.execute("SELECT id FROM article_decisions WHERE revision_id = ?",
                                              (articles[0]["current_revision_id"],)).fetchone()[0]
        connection.execute("INSERT INTO lyric_documents (id, article_revision_id, selection_decision_id, source_title, source_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("good", articles[0]["current_revision_id"], correct_decision, "Zdroj", "https://example.org", "2026-11-02T00:00:00Z"))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE lyric_documents SET selection_decision_id = ? WHERE id = 'good'", (other_decision,))
