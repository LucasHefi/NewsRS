from datetime import datetime, timezone

import pytest

from newsrs.rss_parse import FeedParseError, parse_feed


def test_parses_rss_and_deduplicates_guid_or_article_url():
    xml = b'''<?xml version="1.0"?>
    <rss version="2.0"><channel><title>Example</title>
      <item><guid>one</guid><link>https://example.org/a#top</link><title>Prvni</title>
        <description>Obsah zpravy</description><pubDate>Mon, 02 Nov 2026 11:00:00 +0100</pubDate></item>
      <item><guid>one</guid><link>https://example.org/other</link><title>Duplicita ID</title></item>
      <item><guid>two</guid><link>https://example.org/a</link><title>Duplicita URL</title></item>
      <item><guid>three</guid><link>javascript:alert(1)</link><title>Bezpecny text</title></item>
    </channel></rss>'''
    articles = parse_feed(xml, "https://example.org/feed")
    assert [article.title for article in articles] == ["Prvni", "Bezpecny text"]
    assert articles[0].url == "https://example.org/a"
    assert articles[0].published_at == datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc)
    assert articles[1].url is None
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
