"""Import and export source lists without accessing the imported URLs."""
import xml.etree.ElementTree as ET
from io import BytesIO
from datetime import timedelta
from zipfile import ZIP_DEFLATED, ZipFile

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request, validate_feed_url
from newsrs.models import Feed, utc_now

router = APIRouter(prefix="/api/v1/feeds", tags=["feeds"])
MAX_OPML_BYTES = 512 * 1024
MAX_OUTLINES = 2000
MAX_SOURCES = 1000
MAX_EXPORT_SOURCES = 10000
MAX_EXPORT_BYTES = 16 * 1024 * 1024


class OpmlInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(max_length=MAX_OPML_BYTES)


class OpmlResult(BaseModel):
    added: int
    skipped: int


def _xml_safe(value: str) -> str:
    # Older databases may contain titles created before XML character validation.
    return "".join(ch if ord(ch) in (9, 10, 13) or 32 <= ord(ch) <= 0xD7FF or 0xE000 <= ord(ch) <= 0xFFFD or 0x10000 <= ord(ch) <= 0x10FFFF else "\ufffd" for ch in value)


def parse_opml(content: str) -> tuple[list[tuple[str, str]], int]:
    try:
        size = len(content.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ValueError("Soubor OPML obsahuje neplatné znaky.") from exc
    if size > MAX_OPML_BYTES:
        raise ValueError("Soubor OPML je příliš velký.")
    try:
        root = ElementTree.fromstring(content, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ElementTree.ParseError, DefusedXmlException, ValueError, LookupError) as exc:
        raise ValueError("Soubor OPML neobsahuje bezpečné a platné XML.") from exc
    if root.tag != "opml":
        raise ValueError("Soubor není ve formátu OPML.")
    body = root.find("body")
    if body is None:
        raise ValueError("Soubor OPML nemá seznam zdrojů.")
    found, skipped, seen = [], 0, set()
    pending = [(body, 1)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if count > MAX_OUTLINES or depth > 64:
            raise ValueError("Soubor OPML obsahuje příliš mnoho položek nebo úrovní.")
        pending.extend((child, depth + 1) for child in reversed(list(node)))
        if node.tag != "outline":
            continue
        attributes = {key.casefold(): value for key, value in node.attrib.items()}
        if "xmlurl" not in attributes:
            continue  # An outline may be a folder.
        if len(found) + skipped >= MAX_SOURCES:
            raise ValueError(f"Jeden import může obsahovat nejvýše {MAX_SOURCES} zdrojů.")
        try:
            url = validate_feed_url(attributes["xmlurl"])
        except ValueError:
            skipped += 1
            continue
        title = " ".join((attributes.get("title") or attributes.get("text") or url).split())[:300]
        if not title or url in seen:
            skipped += 1
            continue
        found.append((title, url))
        seen.add(url)
    return found, skipped


@router.post("/import-opml", response_model=OpmlResult)
def import_opml(data: OpmlInput, session: Session = Depends(session_for_request)):
    try:
        feeds, skipped = parse_opml(data.content)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.execute(text("BEGIN IMMEDIATE"))
    existing = set(session.scalars(select(Feed.url)))
    added = 0
    next_refresh = utc_now() + timedelta(minutes=10)
    for title, url in feeds:
        if url in existing:
            skipped += 1
            continue
        session.add(Feed(title=title, url=url, enabled=True, refresh_interval_minutes=10, next_refresh_at=next_refresh))
        existing.add(url)
        added += 1
    session.commit()
    return OpmlResult(added=added, skipped=skipped)


@router.get("/export-opml")
def export_opml(session: Session = Depends(session_for_request)):
    root = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(root, "head")
    ET.SubElement(head, "title").text = "NewsRS — RSS zdroje"
    body = ET.SubElement(root, "body")
    for feed in session.scalars(select(Feed).order_by(Feed.title, Feed.id)):
        title, url = _xml_safe(feed.title), _xml_safe(feed.url)
        ET.SubElement(body, "outline", {"type": "rss", "text": title, "title": title, "xmlUrl": url})
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return Response(content=xml, media_type="text/x-opml; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="newsrs-zdroje.opml"'})


@router.get("/export-opml-parts")
def export_opml_parts(session: Session = Depends(session_for_request)):
    """Export bounded OPML files which each fit the corresponding import limits."""
    prefix = b'<?xml version="1.0" encoding="utf-8"?><opml version="2.0"><body>'
    suffix = b'</body></opml>'
    archive = BytesIO()
    parts = 0
    count = 0
    total = 0
    chunk = []
    chunk_size = len(prefix) + len(suffix)
    with ZipFile(archive, 'w', compression=ZIP_DEFLATED) as zipped:
        def flush():
            nonlocal parts, chunk, chunk_size
            parts += 1
            zipped.writestr(f'newsrs-zdroje-{parts:04d}.opml', prefix + b''.join(chunk) + suffix)
            chunk = []
            chunk_size = len(prefix) + len(suffix)

        for feed in session.scalars(select(Feed).order_by(Feed.title, Feed.id)):
            count += 1
            if count > MAX_EXPORT_SOURCES:
                raise HTTPException(413, 'Rozdělený export podporuje nejvýše 10 000 zdrojů.')
            title, url = _xml_safe(feed.title), _xml_safe(feed.url)
            entry = ET.tostring(ET.Element('outline', {'type': 'rss', 'text': title, 'title': title, 'xmlUrl': url}), encoding='utf-8')
            if len(entry) + len(prefix) + len(suffix) > MAX_OPML_BYTES:
                raise HTTPException(413, 'Jeden zdroj je pro export příliš velký.')
            total += len(entry)
            if total > MAX_EXPORT_BYTES:
                raise HTTPException(413, 'Rozdělený export je příliš velký.')
            if len(chunk) >= MAX_SOURCES or chunk_size + len(entry) > MAX_OPML_BYTES:
                flush()
            chunk.append(entry)
            chunk_size += len(entry)
        if chunk or not parts:
            flush()
    return Response(content=archive.getvalue(), media_type='application/zip', headers={
        'Content-Disposition': 'attachment; filename="newsrs-zdroje-casti.zip"',
        'Cache-Control': 'private, no-store',
    })
