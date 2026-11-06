from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine
from newsrs.main import app
from newsrs.migrate import upgrade_database
from newsrs.models import Article, ArticleRevision, Feed
from newsrs.rss_fetch import FeedResponse
import pytest


def test_manual_refresh_failure_is_visible_and_success_clears_it(tmp_path, monkeypatch):
    from newsrs.rss_fetch import FetchError
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zpravy', 'url': 'https://example.org/feed'}).json()
    endpoint = f"/api/v1/feeds/{feed['id']}/refresh"
    def fail(*args, **kwargs):
        raise FetchError('Zdroj je dočasně nedostupný.')
    monkeypatch.setattr('newsrs.refresh.fetch_feed', fail)
    assert client.post(endpoint).status_code == 502
    saved = client.get('/api/v1/feeds').json()[0]
    assert saved['last_refresh_error'] == 'Zdroj je dočasně nedostupný.'
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            assert session.get(Feed, feed['id']).refresh_failures == 0
    finally:
        engine.dispose()
    assert any(issue['key'] == 'feeds' for issue in client.get('/api/v1/alerts').json()['issues'])
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw:
                        FeedResponse(200, b'<rss><channel/></rss>', None, None, url))
    assert client.post(endpoint).status_code == 200
    assert client.get('/api/v1/feeds').json()[0]['last_refresh_error'] is None
    assert all(issue['key'] != 'feeds' for issue in client.get('/api/v1/alerts').json()['issues'])


def test_older_manual_failure_does_not_replace_newer_success(tmp_path, monkeypatch):
    from newsrs.refresh import refresh_feed
    from newsrs.rss_fetch import FetchError
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zpravy', 'url': 'https://example.org/feed'}).json()
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    def older_failure(url, **kwargs):
        monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw:
                            FeedResponse(200, b'<rss><channel/></rss>', None, None, url))
        with Session(engine) as session:
            assert refresh_feed(feed['id'], session).unchanged is False
        raise FetchError('Stará chyba načítání.')
    try:
        monkeypatch.setattr('newsrs.refresh.fetch_feed', older_failure)
        assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 502
        saved = client.get('/api/v1/feeds').json()[0]
        assert saved['last_fetched_at'] is not None and saved['last_refresh_error'] is None
    finally:
        engine.dispose()


def test_diagnostic_failure_does_not_invalidate_concurrent_success(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from newsrs.refresh import refresh_feed
    from newsrs.rss_fetch import FetchError
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Zpravy', 'url': 'https://example.org/feed'}).json()
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    def success_after_failure(url, **kwargs):
        def fail(*args, **kw): raise FetchError('Souběžná chyba.')
        monkeypatch.setattr('newsrs.refresh.fetch_feed', fail)
        with Session(engine) as session:
            with pytest.raises(HTTPException) as error:
                refresh_feed(feed['id'], session)
            assert error.value.status_code == 502
        return FeedResponse(200, b'<rss><channel/></rss>', None, None, url)
    try:
        monkeypatch.setattr('newsrs.refresh.fetch_feed', success_after_failure)
        assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
        saved = client.get('/api/v1/feeds').json()[0]
        assert saved['last_fetched_at'] is not None and saved['last_refresh_error'] is None
    finally:
        engine.dispose()


@pytest.mark.parametrize('replacement', [b'', b'<link href="javascript:alert(1)"/>',
                                          b'<link xml:base="file:///tmp/" href="item"/>'])
def test_removed_or_invalid_atom_link_does_not_keep_old_provenance(tmp_path, monkeypatch, replacement):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Atom', 'url': 'https://example.org/feed'}).json()
    def xml(link):
        return (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>tag:example:1</id>'
                b'<title>Zprava</title>' + link + b'</entry></feed>')
    state = {'body': xml(b'<link href="https://example.org/old"/>')}
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, state['body'], None, None, url))
    path = f"/api/v1/feeds/{feed['id']}/refresh"
    assert client.post(path).json()['added'] == 1
    original = client.get('/api/v1/articles').json()[0]
    assert client.post(f"/api/v1/articles/{original['id']}/decision", json={'decision': 'selected'}).status_code == 200
    state['body'] = xml(replacement)
    result = client.post(path).json()
    assert (result['added'], result['updated'], result['changed'], result['selections_stale']) == (0, 1, 1, 1)
    articles = client.get('/api/v1/articles').json()
    assert len(articles) == 1 and articles[0]['id'] == original['id']
    assert articles[0]['url'] is None and articles[0]['decision_stale']
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            versions = list(session.scalars(select(ArticleRevision).where(ArticleRevision.article_id == original['id'])
                                            .order_by(ArticleRevision.sequence)))
            assert [version.url for version in versions] == ['https://example.org/old', None]
    finally:
        engine.dispose()


def test_atom_base_correction_updates_existing_article_and_stales_selection(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Atom', 'url': 'https://example.org/feed'}).json()
    body = {'value': b'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Zprava</title><link href="item"/></entry></feed>'''}
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body['value'], None, None, url))
    path = f"/api/v1/feeds/{feed['id']}/refresh"
    assert client.post(path).json()['added'] == 1
    article = client.get('/api/v1/articles').json()[0]
    assert article['url'] == 'https://example.org/item'
    assert client.post(f"/api/v1/articles/{article['id']}/decision", json={'decision': 'selected'}).status_code == 200
    body['value'] = b'''<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://news.example/">
      <entry><title>Zprava</title><link href="item"/></entry></feed>'''
    result = client.post(path).json()
    assert (result['added'], result['updated'], result['changed'], result['selections_stale']) == (0, 1, 1, 1)
    articles = client.get('/api/v1/articles').json()
    assert len(articles) == 1 and articles[0]['id'] == article['id']
    assert articles[0]['url'] == 'https://news.example/item' and articles[0]['decision_stale']


def test_atom_preferred_html_updates_existing_article_and_stales_selection(tmp_path, monkeypatch):
    from newsrs.article_revisions import ensure_current_revision
    from newsrs.models import ArticleDecision
    from newsrs.refresh import refresh_feed
    from newsrs.rss_parse import parse_feed
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    body = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Zprava</title>
      <link type="application/pdf" href="paper.pdf"/><link type="text/html" href="story"/>
    </entry></feed>'''
    parsed, = parse_feed(body, 'https://example.org/feed')
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            feed = Feed(title='Atom', url='https://example.org/feed'); session.add(feed); session.flush()
            article = Article(feed_id=feed.id, identity_key=parsed.identity_key, title=parsed.title,
                              url='https://example.org/paper.pdf')
            session.add(article); session.flush()
            revision = ensure_current_revision(session, article)
            session.add(ArticleDecision(article_id=article.id, sequence=1, revision_id=revision.id, decision='selected'))
            article_id, feed_id, old_revision = article.id, feed.id, revision.id
            session.commit()
        monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body, None, None, url))
        with Session(engine) as session:
            result = refresh_feed(feed_id, session)
            assert (result.added, result.updated, result.changed, result.selections_stale) == (0, 1, 1, 1)
            articles = list(session.scalars(select(Article)))
            assert len(articles) == 1 and articles[0].id == article_id
            assert articles[0].url == 'https://example.org/story'
            revisions = list(session.scalars(select(ArticleRevision).where(ArticleRevision.article_id == article_id)
                                             .order_by(ArticleRevision.sequence)))
            assert [revision.url for revision in revisions] == ['https://example.org/paper.pdf', 'https://example.org/story']
            assert session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article_id)).revision_id == old_revision
    finally:
        engine.dispose()


def test_fallback_content_refresh_preserves_identity_and_marks_selection_stale(tmp_path, monkeypatch):
    from newsrs.article_revisions import ensure_current_revision
    from newsrs.models import ArticleDecision
    from newsrs.refresh import refresh_feed
    from newsrs.rss_parse import parse_feed
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    body = b'''<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
      <item><title>Zprava</title><description> </description>
      <content:encoded><![CDATA[<p>Novy podklad</p>]]></content:encoded></item></channel></rss>'''
    parsed, = parse_feed(body, 'https://example.org/feed')
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            feed = Feed(title='RSS', url='https://example.org/feed'); session.add(feed); session.flush()
            article = Article(feed_id=feed.id, identity_key=parsed.identity_key, title=parsed.title, summary=None)
            session.add(article); session.flush()
            revision = ensure_current_revision(session, article)
            session.add(ArticleDecision(article_id=article.id, sequence=1, revision_id=revision.id, decision='selected'))
            article_id, feed_id = article.id, feed.id
            session.commit()
        monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body, None, None, url))
        with Session(engine) as session:
            result = refresh_feed(feed_id, session)
            assert (result.added, result.updated, result.changed, result.selections_stale) == (0, 1, 1, 1)
            articles = list(session.scalars(select(Article)))
            assert len(articles) == 1 and articles[0].id == article_id and articles[0].summary == 'Novy podklad'
            revisions = list(session.scalars(select(ArticleRevision).where(ArticleRevision.article_id == article_id)
                                             .order_by(ArticleRevision.sequence)))
            assert [revision.summary for revision in revisions] == [None, 'Novy podklad']
    finally:
        engine.dispose()


def test_atom_preferred_html_refresh_through_api(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Atom', 'url': 'https://example.org/feed'}).json()
    state = {'body': b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Zprava</title>
      <link type="application/pdf" href="paper.pdf"/></entry></feed>'''}
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, state['body'], None, None, url))
    endpoint = f"/api/v1/feeds/{feed['id']}/refresh"
    assert client.post(endpoint).json()['added'] == 1
    before = client.get('/api/v1/articles').json()[0]
    assert client.post(f"/api/v1/articles/{before['id']}/decision", json={'decision': 'selected'}).status_code == 200
    state['body'] = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Zprava</title>
      <link type="application/pdf" href="paper.pdf"/><link type="text/html" href="story"/></entry></feed>'''
    result = client.post(endpoint).json()
    assert (result['added'], result['updated'], result['changed'], result['selections_stale']) == (0, 1, 1, 1)
    after = client.get('/api/v1/articles').json()
    assert len(after) == 1 and after[0]['id'] == before['id'] and after[0]['decision_stale']
    assert after[0]['url'] == 'https://example.org/story'


def test_atom_invalid_first_alternate_updates_selected_article_through_api(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Atom', 'url': 'https://example.org/feed'}).json()
    state = {'body': b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>one</id><title>Zprava</title>
      <link href="https://example.org/old"/></entry></feed>'''}
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, state['body'], None, None, url))
    endpoint = f"/api/v1/feeds/{feed['id']}/refresh"
    assert client.post(endpoint).json()['added'] == 1
    before = client.get('/api/v1/articles').json()[0]
    assert client.post(f"/api/v1/articles/{before['id']}/decision", json={'decision': 'selected'}).status_code == 200
    state['body'] = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>one</id><title>Zprava</title>
      <link href="file:///tmp/invalid"/><link href="https://example.org/new"/></entry></feed>'''
    result = client.post(endpoint).json()
    assert (result['added'], result['updated'], result['changed'], result['selections_stale']) == (0, 1, 1, 1)
    after = client.get('/api/v1/articles').json()
    assert len(after) == 1 and after[0]['id'] == before['id'] and after[0]['decision_stale']
    assert after[0]['url'] == 'https://example.org/new'
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        with Session(engine) as session:
            revisions = session.scalars(select(ArticleRevision).where(ArticleRevision.article_id == before['id'])
                                        .order_by(ArticleRevision.sequence)).all()
            assert [revision.url for revision in revisions] == ['https://example.org/old', 'https://example.org/new']
    finally:
        engine.dispose()


def test_atom_publication_date_correction_updates_existing_idless_article(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed = client.post('/api/v1/feeds', json={'title': 'Atom', 'url': 'https://example.org/feed'}).json()
    body = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Zprava</title>
      <updated>2026-11-05T12:00:00Z</updated><published>2026-11-01T12:00:00Z</published></entry></feed>'''
    # Populate the old stored observation explicitly, as produced before the
    # parser began preferring the publication date.
    from newsrs.rss_parse import parse_feed
    entry, = parse_feed(body, 'https://example.org/feed')
    engine = create_sqlite_engine(tmp_path / 'newsrs.sqlite3')
    try:
        from datetime import datetime, timezone
        with Session(engine) as session:
            session.add(Article(feed_id=feed['id'], identity_key=entry.identity_key, title=entry.title,
                                published_at=datetime(2026, 11, 5, 12, tzinfo=timezone.utc)))
            session.commit()
        before = client.get('/api/v1/articles').json()[0]
        assert client.post(f"/api/v1/articles/{before['id']}/decision", json={'decision': 'selected'}).status_code == 200
        monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(200, body, None, None, url))
        result = client.post(f"/api/v1/feeds/{feed['id']}/refresh").json()
        assert (result['added'], result['updated'], result['changed'], result['selections_stale']) == (0, 1, 1, 1)
        after = client.get('/api/v1/articles').json()
        assert len(after) == 1 and after[0]['id'] == before['id'] and after[0]['decision_stale']
        assert after[0]['published_at'].startswith('2026-11-01T12:00:00')
    finally:
        engine.dispose()


def test_refresh_is_transactional_deduplicated_and_preserves_provenance(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zprávy", "url": "https://example.org/feed"}).json()
    xml = b'''<rss><channel><item><guid>1</guid><title>First</title>
        <link>https://example.org/article</link></item></channel></rss>'''
    calls = []

    def fetch(url, **headers):
        calls.append(headers)
        return FeedResponse(200, xml, '"v1"', None, url)

    monkeypatch.setattr("newsrs.refresh.fetch_feed", fetch)
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").json() == {
        "added": 1, "auto_selected": 0, "updated": 0, "changed": 0, "selections_stale": 0, "conflicts": 0, "unchanged": False}
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").json()["added"] == 0
    assert calls[-1]["etag"] == '"v1"'
    assert client.get("/api/v1/feeds").json()[0]["last_fetched_at"] is not None

    engine = create_sqlite_engine(tmp_path / "newsrs.sqlite3")
    try:
        with Session(engine) as session:
            articles = list(session.scalars(select(Article)))
            assert len(articles) == 1
            assert articles[0].feed_id == feed["id"]
            assert articles[0].url == "https://example.org/article"
    finally:
        engine.dispose()
    assert client.delete(f"/api/v1/feeds/{feed['id']}").status_code == 409

    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw: FeedResponse(304, b"", None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").json()["unchanged"] is True
    client.patch(f"/api/v1/feeds/{feed['id']}", json={"enabled": False})
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 409


def test_refresh_never_saves_cross_origin_validator_or_stale_result(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/feed"}).json()
    xml = b"<rss><channel><item><title>Test</title></item></channel></rss>"
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw:
                        FeedResponse(200, xml, '"other-server"', None, "https://other.example/feed"))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 200
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            assert session.get(Feed, feed["id"]).etag is None

        def fetch_then_pause(url, **kw):
            with Session(engine) as session:
                source = session.get(Feed, feed["id"])
                source.enabled = False
                session.commit()
            return FeedResponse(200, xml, None, None, url)

        monkeypatch.setattr("newsrs.refresh.fetch_feed", fetch_then_pause)
        assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 409
    finally:
        engine.dispose()


def test_bad_xml_is_not_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    client = TestClient(app)
    feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "https://example.org/feed"}).json()
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw:
                        FeedResponse(200, b"<!DOCTYPE rss><rss/>", None, None, url))
    assert client.post(f"/api/v1/feeds/{feed['id']}/refresh").status_code == 502
    assert client.get("/api/v1/feeds").json()[0]["last_fetched_at"] is None


def test_conflicting_feed_retries_without_cache_and_keeps_persistent_warning(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSRS_DATA_DIR', str(tmp_path))
    upgrade_database(tmp_path / 'newsrs.sqlite3')
    client = TestClient(app)
    feed_id = client.post('/api/v1/feeds', json={'title': 'Konflikt', 'url': 'https://example.org/feed'}).json()['id']
    path = f'/api/v1/feeds/{feed_id}/refresh'
    initial = b'''<rss><channel>
        <item><guid>one</guid><title>Prvni</title><link>https://example.org/1</link></item>
        <item><guid>two</guid><title>Druha</title><link>https://example.org/2</link></item>
        </channel></rss>'''
    collision = b'''<rss><channel><item><guid>one</guid><title>Nejasna</title>
        <link>https://example.org/2</link></item></channel></rss>'''
    calls = []
    state = {'body': initial}
    def fetch(url, **headers):
        calls.append(headers)
        return FeedResponse(200, state['body'], '"feed-v1"', 'Wed, 21 Oct 2015 07:28:00 GMT', url)
    monkeypatch.setattr('newsrs.refresh.fetch_feed', fetch)
    assert client.post(path).json()['added'] == 2
    before = client.get('/api/v1/articles').json()
    state['body'] = collision
    assert client.post(path).json()['conflicts'] == 1
    assert calls[-1]['etag'] == '"feed-v1"'
    assert client.get('/api/v1/articles').json() == before
    source = client.get('/api/v1/feeds').json()[0]
    assert source['last_refresh_conflicts'] == 1
    assert any(issue['key'] == 'feeds' and issue['count'] == 1 for issue in client.get('/api/v1/alerts').json()['issues'])
    assert client.patch(f'/api/v1/feeds/{feed_id}', json={'refresh_interval_minutes': 5}).json()['last_refresh_conflicts'] == 1
    assert client.post(path).json()['conflicts'] == 1
    assert calls[-1]['etag'] is None and calls[-1]['last_modified'] is None
    monkeypatch.setattr('newsrs.refresh.fetch_feed', lambda url, **kw: FeedResponse(304, b'', None, None, url))
    assert client.post(path).status_code == 502
    assert client.get('/api/v1/feeds').json()[0]['last_refresh_conflicts'] == 1
    # A subsequent complete response describes what is currently in the feed;
    # it does not prove any previously skipped item was merged or accepted.
    state['body'] = initial
    monkeypatch.setattr('newsrs.refresh.fetch_feed', fetch)
    assert client.post(path).json()['conflicts'] == 0
    assert client.get('/api/v1/feeds').json()[0]['last_refresh_conflicts'] == 0
    assert calls[-1]['etag'] is None
    assert client.post(path).json()['conflicts'] == 0
    assert calls[-1]['etag'] == '"feed-v1"'
