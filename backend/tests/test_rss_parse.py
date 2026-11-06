from datetime import datetime, timezone

import pytest

from newsrs.rss_parse import FeedParseError, MAX_ITEMS, parse_feed


def test_item_limit_includes_late_exact_duplicates_without_silently_truncating():
    items = [f'<item><guid>{i}</guid><title>Zprava {i}</title></item>' for i in range(MAX_ITEMS)]
    body = lambda parts: ('<rss><channel>' + ''.join(parts) + '</channel></rss>').encode()
    parsed = parse_feed(body(items + [items[0]]), 'https://example.org/feed')
    assert len(parsed) == MAX_ITEMS
    assert parsed[-1].title == f'Zprava {MAX_ITEMS - 1}'
    with pytest.raises(FeedParseError, match='více než 1000 různých položek'):
        parse_feed(body(items + ['<item><guid>0</guid><title>Jiná podoba</title></item>']),
                   'https://example.org/feed')


def test_preserves_distinct_observations_with_shared_identifiers():
    xml = b'''<?xml version="1.0"?>
    <rss version="2.0"><channel><title>Example</title>
      <item><guid>one</guid><link>https://example.org/a#top</link><title>Prvni</title>
        <description>Obsah zpravy</description><pubDate>Mon, 02 Nov 2026 11:00:00 +0100</pubDate></item>
      <item><guid>one</guid><link>https://example.org/other</link><title>Duplicita ID</title></item>
      <item><guid>two</guid><link>https://example.org/a</link><title>Duplicita URL</title></item>
      <item><guid>two</guid><link>https://example.org/a</link><title>Duplicita URL</title></item>
      <item><guid>three</guid><link>javascript:alert(1)</link><title>Bezpecny text</title></item>
    </channel></rss>'''
    articles = parse_feed(xml, "https://example.org/feed")
    assert [article.title for article in articles] == ["Prvni", "Duplicita ID", "Duplicita URL", "Bezpecny text"]
    assert articles[0].url == "https://example.org/a"
    assert articles[0].published_at == datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
    assert articles[3].url is None
    assert len(articles[0].identity_key) == 64


def test_parses_atom_relative_links_and_timezone():
    xml = b'''<feed xmlns="http://www.w3.org/2005/Atom"><title>Test</title>
      <entry><id>tag:example:1</id><title>Article</title><link href="/news/1"/>
      <updated>2026-11-02T12:30:00+01:00</updated><summary>Brief</summary></entry></feed>'''
    article, = parse_feed(xml, "https://example.org/feed")
    assert article.url == "https://example.org/news/1"
    assert article.external_id == "tag:example:1"
    assert article.published_at == datetime(2026, 11, 2, 11, 30, tzinfo=timezone.utc)
    assert article.summary == "Brief"


def test_publication_date_precedes_update_regardless_of_atom_element_order():
    import hashlib
    xml = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Article</title>
      <updated>2026-11-05T12:00:00Z</updated><published>2026-11-01T12:00:00Z</published>
    </entry></feed>'''
    article, = parse_feed(xml, 'https://example.org/feed')
    assert article.published_at == datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)
    assert article.identity_key == hashlib.sha256(b'content:Article\n\n2026-11-05T12:00:00+00:00').hexdigest()


def test_rss_pubdate_precedes_other_dates_and_invalid_dates_fall_back():
    xml = b'''<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
      <item><guid>1</guid><title>First</title><dc:date>2026-11-05T12:00:00Z</dc:date>
        <pubDate>Sun, 01 Nov 2026 12:00:00 +0000</pubDate></item>
      <item><guid>2</guid><title>Second</title><pubDate>invalid</pubDate>
        <dc:date>2026-11-02T12:00:00Z</dc:date></item></channel></rss>'''
    first, second = parse_feed(xml, 'https://example.org/feed')
    assert first.published_at == datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
    assert second.published_at == datetime(2026, 11, 2, 12, tzinfo=timezone.utc)


def test_atom_xml_base_is_inherited_at_feed_entry_and_link():
    xml = b'''<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://news.example/root/">
      <entry xml:base="region/"><id>tag:example:1</id><title>Article</title>
        <link xml:base="../stories/" href="item-1"/></entry>
      <entry><id>tag:example:2</id><title>Absolute</title><link href="https://other.example/news"/></entry>
    </feed>'''
    first, second = parse_feed(xml, 'https://feed.example/redirected/feed.xml')
    assert first.url == 'https://news.example/root/stories/item-1'
    assert second.url == 'https://other.example/news'


@pytest.mark.parametrize('base', ['file:///tmp/', 'https://user:pass@example.org/', 'https://example.org/?token=secret'])
def test_atom_rejects_unsafe_xml_base(base):
    xml = f'''<feed xmlns="http://www.w3.org/2005/Atom"><entry xml:base="{base}">
      <id>tag:example:1</id><title>Article</title><link href="item"/></entry></feed>'''.encode()
    article, = parse_feed(xml, 'https://example.org/feed')
    assert article.url is None


def test_atom_base_correction_preserves_legacy_identity_without_id():
    import hashlib
    xml = b'''<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://news.example/">
      <entry><title>Article</title><link href="item"/></entry></feed>'''
    article, = parse_feed(xml, 'https://example.org/feed')
    assert article.url == 'https://news.example/item'
    assert article.identity_key == hashlib.sha256(b'url:https://example.org/item').hexdigest()


def test_atom_prefers_html_alternate_without_changing_legacy_identity():
    import hashlib
    xml = b'''<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://news.example/">
      <entry><title>Article</title><link type="application/pdf" href="paper.pdf"/>
        <link type="text/html; charset=utf-8" xml:base="articles/" href="item"/></entry>
      <entry><id>other</id><title>Other</title><link type="application/pdf" href="only.pdf"/></entry>
    </feed>'''
    first, second = parse_feed(xml, 'https://example.org/feed')
    assert first.url == 'https://news.example/articles/item'
    assert first.identity_key == hashlib.sha256(b'url:https://example.org/paper.pdf').hexdigest()
    assert second.url == 'https://news.example/only.pdf'


def test_atom_tries_other_alternates_after_an_invalid_address_or_base():
    import hashlib
    xml = b'''<feed xmlns="http://www.w3.org/2005/Atom" xml:base="https://news.example/root/">
      <entry><title>Article</title><link type="application/pdf" href="paper.pdf"/>
        <link type="text/html" href="javascript:alert(1)"/>
        <link type="text/html" xml:base="file:///tmp/" href="bad"/>
        <link type="text/html" xml:base="stories/" href="good"/></entry>
      <entry><id>other</id><title>Other</title><link href="file:///tmp/a"/>
        <link type="application/pdf" href="only.pdf"/></entry>
      <entry><id>none</id><title>None</title><link href="file:///tmp/a"/>
        <link xml:base="file:///tmp/" href="b"/></entry></feed>'''
    first, second, third = parse_feed(xml, 'https://example.org/feed')
    assert first.url == 'https://news.example/root/stories/good'
    assert first.identity_key == hashlib.sha256(b'url:https://example.org/paper.pdf').hexdigest()
    assert second.url == 'https://news.example/root/only.pdf'
    assert third.url is None


@pytest.mark.parametrize("xml", [
    b'<!DOCTYPE rss [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><rss><channel><item><title>&xxe;</title></item></channel></rss>',
    b'<!DOCTYPE rss><rss><channel/></rss>',
    b'<html><body>Not a feed</body></html>',
    b'<?xml version="1.0" encoding="NotAnEncoding"?><rss/>',
    b'<rss>' + b'<nested>' * 70 + b'</nested>' * 70 + b'</rss>',
])
def test_rejects_unsafe_invalid_or_excessively_nested_xml(xml):
    with pytest.raises(FeedParseError):
        parse_feed(xml, "https://example.org/feed")


def test_rss_html_summary_is_readable_and_does_not_keep_active_markup():
    xml = b'''<rss><channel><item><guid>x</guid><title>Title</title>
      <description><![CDATA[<p>Prvni <b>cast</b>.</p><p>Druha<br>cast &amp; text.</p>
      <script>alert('not-content')</script><style>bad{}</style><iframe>hidden</iframe>
      <img src="https://outside.example/image" onerror="bad()">]]></description>
      </item></channel></rss>'''
    article, = parse_feed(xml, 'https://example.org/feed')
    assert article.summary == 'Prvni cast. Druha cast & text.'


def test_atom_text_html_and_xhtml_have_distinct_semantics():
    xml = b'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>1</id><title>Plain</title><summary type="text">2 &lt; 3 and &lt;b&gt;literal&lt;/b&gt;</summary></entry>
      <entry><id>2</id><title>Html</title><content type="html">&lt;p&gt;First&lt;/p&gt;&lt;p&gt;Second&lt;/p&gt;</content><summary type="html">&lt;p&gt;Brief&lt;/p&gt;&lt;script&gt;ignore&lt;/script&gt;</summary></entry>
      <entry><id>3</id><title>Xhtml</title><summary type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"><p>One <strong>word</strong>.</p><p>Two<br/>lines.</p><script>ignore</script></div></summary></entry>
      <entry><id>4</id><title>External</title><content src="https://example.org/elsewhere" type="text/html"/></entry>
      <entry><id>5</id><title>Other</title><content type="application/json">{"not":"summary"}</content></entry>
    </feed>'''
    articles = parse_feed(xml, 'https://example.org/feed')
    assert [item.summary for item in articles] == ['2 < 3 and <b>literal</b>', 'Brief', 'One word. Two lines.', None, None]


def test_rss_content_encoded_fallback_and_length_limit():
    xml = (b'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
           b'<item><guid>1</guid><title>T</title><content:encoded><![CDATA[<p>' + b'A' * 22000 + b'</p>]]></content:encoded></item>'
           b'<item><guid>2</guid><title>Summary</title><description>Short</description><content:encoded><![CDATA[<p>Long content</p>]]></content:encoded></item>'
           b'</channel></rss>')
    articles = parse_feed(xml, 'https://example.org/feed')
    assert articles[0].summary == 'A' * 20000
    assert articles[1].summary == 'Short'


def test_empty_or_unusable_summary_falls_back_to_local_content():
    rss = b'''<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
      <item><guid>1</guid><title>A</title><description> </description><content:encoded><![CDATA[<p>Body</p>]]></content:encoded></item>
      <item><guid>2</guid><title>B</title><description><![CDATA[<script>bad()</script>]]></description><content:encoded><![CDATA[<p>Safe</p>]]></content:encoded></item>
      <item><guid>3</guid><title>C</title><description>Preferred</description><content:encoded>Other</content:encoded></item>
      </channel></rss>'''
    assert [a.summary for a in parse_feed(rss, 'https://example.org/feed')] == ['Body', 'Safe', 'Preferred']
    atom = b'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><id>1</id><title>A</title><summary type="html">&lt;script&gt;bad()&lt;/script&gt;</summary><content type="html">&lt;p&gt;Body&lt;/p&gt;</content></entry>
      <entry><id>2</id><title>B</title><summary> </summary><content src="https://example.org/external"/></entry>
      <entry><id>3</id><title>C</title><summary>Preferred</summary><content>Other</content></entry>
      </feed>'''
    assert [a.summary for a in parse_feed(atom, 'https://example.org/feed')] == ['Body', None, 'Preferred']


def test_normalized_summary_preserves_legacy_fallback_identity_without_guid_or_url():
    import hashlib
    xml = b'<rss><channel><item><title>T</title><description><![CDATA[<p>Text</p>]]></description></item></channel></rss>'
    article, = parse_feed(xml, 'https://example.org/feed')
    assert article.summary == 'Text'
    assert article.identity_key == hashlib.sha256(b'content:T\n<p>Text</p>\n').hexdigest()
