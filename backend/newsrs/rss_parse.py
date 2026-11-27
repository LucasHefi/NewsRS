"""Parse untrusted RSS/Atom without expanding DTDs or fetching article pages."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
from html.parser import HTMLParser
import unicodedata
from urllib.parse import urljoin
from xml.etree import ElementTree as XmlTree

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from newsrs.feeds import validate_feed_url

MAX_ITEMS = 1000
MAX_NODES = 20000
MAX_DEPTH = 64
MAX_BYTES = 2 * 1024 * 1024


class FeedParseError(Exception):
    pass


@dataclass(frozen=True)
class ParsedArticle:
    identity_key: str
    external_id: str | None
    url: str | None
    title: str
    summary: str | None
    published_at: datetime | None
    image_url: str | None = field(default=None, compare=False)


def _local_name(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _first(node, *names):
    wanted = set(names)
    return next((child for child in node if _local_name(child.tag) in wanted), None)


def _text(node, limit: int) -> str:
    if node is None:
        return ""
    return " ".join("".join(node.itertext()).split())[:limit]


# Formatting is converted to ordinary text, never rendered as HTML.
_BLOCKS = frozenset({'p', 'div', 'br', 'hr', 'li', 'ul', 'ol', 'blockquote', 'pre',
                     'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'table', 'tr', 'td', 'th', 'section', 'article'})
_OMIT = frozenset({'script', 'style', 'template', 'noscript', 'iframe', 'object', 'svg', 'math', 'head'})
_CONTENT_NS = 'http://purl.org/rss/1.0/modules/content/'


class _FeedText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.omitted = 0

    def handle_starttag(self, tag, _attrs):
        tag = tag.rsplit(':', 1)[-1]
        if tag in _OMIT:
            if not self.omitted:
                self.parts.append(' ')
            self.omitted += 1
        elif not self.omitted and tag in _BLOCKS:
            self.parts.append(' ')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.rsplit(':', 1)[-1]
        if self.omitted:
            if tag in _OMIT:
                self.omitted -= 1
                if not self.omitted:
                    self.parts.append(' ')
        elif tag in _BLOCKS:
            self.parts.append(' ')

    def handle_data(self, value):
        if not self.omitted:
            self.parts.append(value)


def _summary_node(node, atom: bool) -> str | None:
    if atom:
        if node is None or node.get('src') is not None:
            return None
        kind = node.get('type', 'text').lower().strip()
        if kind not in {'text', 'text/plain', 'html', 'text/html', 'xhtml', 'application/xhtml+xml'}:
            return None
        if kind in {'text', 'text/plain'} and len(node) == 0:
            return _text(node, 20000) or None
    elif node is None:
        return None
    # XML children are serialized to preserve element boundaries. Text-only
    # HTML fields have already been XML-decoded and must be parsed directly.
    raw = XmlTree.tostring(node, encoding='unicode', method='html') if len(node) else (node.text or '')
    parser = _FeedText()
    try:
        parser.feed(raw)
        parser.close()
    except (ValueError, AssertionError):
        return None
    return ' '.join(''.join(parser.parts).split())[:20000] or None


def _summary(entry, atom: bool) -> str | None:
    if atom:
        candidates = (_first(entry, 'summary'), _first(entry, 'content'))
    else:
        candidates = (_first(entry, 'description'),
                      next((child for child in entry if child.tag == '{' + _CONTENT_NS + '}encoded'), None))
    # An empty or unusable description must not hide an available local body.
    return next((text for node in candidates if (text := _summary_node(node, atom))), None)


def _date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            result = parsedate_to_datetime(value)
        return result.astimezone(timezone.utc) if result.tzinfo and result.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def _article_url(node, base_url: str, atom: bool, root=None, *, xml_base=True, prefer_html=True) -> str | None:
    value = ""
    if atom:
        links = [child for child in node if _local_name(child.tag) == 'link'
                 and child.get('rel', 'alternate') == 'alternate']
        if prefer_html:
            # Atom may offer multiple representations of the same entry.
            # Prefer a page, or an unspecified type, over feeds, PDF or audio.
            links.sort(key=lambda child: child.get('type', '').split(';', 1)[0].strip().lower()
                       not in ('', 'text/html', 'application/xhtml+xml'))
        for child in links:
            if child.get('href') or not prefer_html:
                value = child.get("href", "")
                candidate_base = base_url
                if xml_base:
                    try:
                        for element in (root, node, child):
                            base = element.get('{http://www.w3.org/XML/1998/namespace}base') if element is not None else None
                            if base is not None:
                                candidate_base = validate_feed_url(urljoin(candidate_base, base))
                    except ValueError:
                        if prefer_html:
                            continue
                        return None
                try:
                    if value:
                        return validate_feed_url(urljoin(candidate_base, value))
                except ValueError:
                    if prefer_html:
                        continue
                if not prefer_html:
                    return None
        return None
    else:
        value = _text(_first(node, "link"), 2048)
    if not value:
        return None
    try:
        return validate_feed_url(urljoin(base_url, value))
    except ValueError:
        return None


def _image_url(entry, root, base_url, atom):
    media = '{http://search.yahoo.com/mrss/}'
    xml_base = '{http://www.w3.org/XML/1998/namespace}base'
    def candidates(node, base):
        for child in node:
            try:
                child_base = urljoin(base, child.get(xml_base, '')) if atom else base
                if child.tag == media + 'group':
                    yield from candidates(child, child_base)
                    continue
                image_type = child.get('type', '').lower().startswith('image/')
                if child.tag == media + 'thumbnail' or (
                    child.tag == media + 'content' and (image_type or child.get('medium') == 'image')
                ) or (not atom and child.tag == 'enclosure' and image_type):
                    value = child.get('url')
                elif atom and _local_name(child.tag) == 'link' and child.get('rel') == 'enclosure' and image_type:
                    value = child.get('href')
                else:
                    continue
                if value:
                    yield validate_feed_url(urljoin(child_base, value))
            except ValueError:
                continue
    try:
        base = urljoin(urljoin(base_url, root.get(xml_base, '')), entry.get(xml_base, '')) if atom else base_url
        return next(candidates(entry, base), None)
    except ValueError:
        return None


def parse_feed(data: bytes, base_url: str) -> list[ParsedArticle]:
    if len(data) > MAX_BYTES:
        raise FeedParseError("XML zdroje je příliš velké.")
    try:
        root = ElementTree.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ElementTree.ParseError, DefusedXmlException, ValueError, LookupError) as exc:
        raise FeedParseError("Zdroj neobsahuje bezpečné a platné XML.") from exc
    pending = [(root, 1)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise FeedParseError("XML zdroje je příliš složité.")
        pending.extend((child, depth + 1) for child in node)

    kind = _local_name(root.tag)
    if kind == "feed":
        atom = True
        nodes = (node for node in root if _local_name(node.tag) == "entry")
    elif kind == "rss":
        atom = False
        channel = _first(root, "channel")
        if channel is None:
            raise FeedParseError("RSS neobsahuje kanál.")
        nodes = (node for node in channel if _local_name(node.tag) == "item")
    elif kind == "rdf":
        atom = False
        nodes = (node for node in root if _local_name(node.tag) == "item")
    else:
        raise FeedParseError("Formát zdroje není RSS ani Atom.")

    articles = []
    seen_entries = set()
    for node in nodes:
        title = _text(_first(node, "title"), 1000)
        if not title:
            continue
        external_id = _text(_first(node, "id" if atom else "guid"), 2049)
        if len(external_id) > 2048:
            external_id = ""
        url = _article_url(node, base_url, atom, root)
        # Preserve the historical key of malformed Atom entries without an
        # id. Correcting a displayed URL must not create duplicate articles.
        legacy_url = _article_url(node, base_url, atom, root, xml_base=False, prefer_html=False) if atom and not external_id else url
        summary = _summary(node, atom)
        # Preserve the pre-normalization identity for items with neither ID
        # nor URL, so upgrading the parser does not manufacture a new item.
        legacy_summary = _text(_first(node, "summary", "description", "content"), 20000) or None
        legacy_published = _date(_text(_first(node, "published", "pubdate", "date", "updated"), 128))
        # A publication date takes precedence over an update date regardless
        # of XML element order. Keep the previous fallback identity stable.
        names = ("published", "pubdate", "date", "updated") if atom else ("pubdate", "published", "date", "updated")
        published = next((date for name in names if (date := _date(_text(_first(node, name), 128)))), None)
        fallback = "\n".join((title, legacy_summary or "", legacy_published.isoformat() if legacy_published else ""))
        source = "id:" + external_id if external_id else "url:" + legacy_url if legacy_url else "content:" + fallback
        identity = hashlib.sha256(unicodedata.normalize("NFC", source).encode("utf-8")).hexdigest()
        entry = ParsedArticle(identity, external_id or None, url, title, summary, published, _image_url(node, root, base_url, atom))
        # Exact duplicate observations carry no new information. Distinct
        # observations sharing a key must reach the refresh transaction, which
        # records them for review instead of silently preferring one.
        if entry in seen_entries:
            continue
        if len(articles) >= MAX_ITEMS:
            raise FeedParseError(f"Zdroj obsahuje více než {MAX_ITEMS} různých položek. Žádné zprávy nebyly změněny; zvolte menší zdroj.")
        articles.append(entry)
        seen_entries.add(entry)
    return articles
