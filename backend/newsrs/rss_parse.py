"""Parse untrusted RSS/Atom without expanding DTDs or fetching article pages."""
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import unicodedata
from urllib.parse import urljoin

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from newsrs.feeds import validate_feed_url

MAX_ITEMS = 200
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


def _local_name(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _first(node, *names):
    wanted = set(names)
    return next((child for child in node if _local_name(child.tag) in wanted), None)


def _text(node, limit: int) -> str:
    if node is None:
        return ""
    return " ".join("".join(node.itertext()).split())[:limit]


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


def _article_url(node, base_url: str, atom: bool) -> str | None:
    value = ""
    if atom:
        for child in node:
            if _local_name(child.tag) == "link" and child.get("rel", "alternate") == "alternate":
                value = child.get("href", "")
                break
    else:
        value = _text(_first(node, "link"), 2048)
    if not value:
        return None
    try:
        return validate_feed_url(urljoin(base_url, value))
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
    seen_ids, seen_urls, seen_keys = set(), set(), set()
    for node in nodes:
        if len(articles) >= MAX_ITEMS:
            break
        title = _text(_first(node, "title"), 1000)
        if not title:
            continue
        external_id = _text(_first(node, "id" if atom else "guid"), 2049)
        if len(external_id) > 2048:
            external_id = ""
        url = _article_url(node, base_url, atom)
        summary = _text(_first(node, "summary", "description", "content"), 20000) or None
        published = _date(_text(_first(node, "published", "pubdate", "date", "updated"), 128))
        if (external_id and external_id in seen_ids) or (url and url in seen_urls):
            continue
        fallback = "\n".join((title, summary or "", published.isoformat() if published else ""))
        source = "id:" + external_id if external_id else "url:" + url if url else "content:" + fallback
        identity = hashlib.sha256(unicodedata.normalize("NFC", source).encode("utf-8")).hexdigest()
        if identity in seen_keys:
            continue
        articles.append(ParsedArticle(identity, external_id or None, url, title, summary, published))
        if external_id:
            seen_ids.add(external_id)
        if url:
            seen_urls.add(url)
        seen_keys.add(identity)
    return articles
