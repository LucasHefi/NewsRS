"""Manual RSS refresh with network work outside the SQLite write transaction."""
from urllib.parse import urlsplit
from datetime import timedelta
from hashlib import sha256
import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from newsrs.feeds import get_feed, session_for_request
from newsrs.feed_conflicts import assigned_observation_keys, record_conflict, time_text
from newsrs.article_revisions import ensure_current_revision
from newsrs.models import Article, ArticleDecision, Feed, FeedSelectionRule, utc_now
from newsrs.selection_rules import select_new_article
from newsrs.rss_fetch import FetchError, fetch_feed
from newsrs.rss_parse import FeedParseError, parse_feed

router = APIRouter(prefix="/api/v1/feeds", tags=["feeds"])


class RefreshResult(BaseModel):
    added: int
    auto_selected: int
    updated: int
    changed: int
    selections_stale: int
    conflicts: int
    unchanged: bool


def _origin(url: str):
    parsed = urlsplit(url)
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


def _batch_conflicts(entries, existing_matches):
    """Find distinct observations in this response that share an identity."""
    keys = {}
    entry_keys = []
    for index, entry in enumerate(entries):
        current_keys = []
        for kind, value in (('identity', entry.identity_key), ('external_id', entry.external_id), ('url', entry.url)):
            if value:
                current_keys.append((kind, value))
        for article in existing_matches[index]:
            current_keys.append(('stored_article', article.id))
        entry_keys.append(current_keys)
        for key in current_keys:
            keys.setdefault(key, []).append(index)
    # Hash complete peers once; the record must change even if an altered
    # peer falls beyond the five titles shown in the interface.
    fingerprints = [sha256(json.dumps({
        'identity': entry.identity_key, 'external_id': entry.external_id, 'url': entry.url,
        'title': entry.title, 'summary': entry.summary,
        'published_at': entry.published_at.isoformat() if entry.published_at else None,
    }, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
                    for entry in entries]
    # A large ambiguous group must not allocate a quadratic matrix of sets.
    # Process each observation separately while retaining the old stable
    # fingerprint format, so existing review decisions remain meaningful.
    ordered_all = sorted(range(len(entries)), key=lambda other: (
        entries[other].identity_key, entries[other].external_id or '', entries[other].url or '',
        entries[other].title, entries[other].summary or '',
        entries[other].published_at.isoformat() if entries[other].published_at else ''))
    result = {}
    for index, current_keys in enumerate(entry_keys):
        matches = {}
        for kind, value in current_keys:
            for other in keys[(kind, value)]:
                if index != other:
                    matches.setdefault(other, set()).add(kind)
        if not matches:
            continue
        ordered = [other for other in ordered_all if other in matches]
        digest = sha256(json.dumps(
            [[fingerprints[other], sorted(matches[other])] for other in ordered],
            separators=(',', ':')).encode('ascii')).hexdigest()
        result[index] = {'count': len(ordered), 'fingerprint': digest, 'items': [
            {'title': entries[other].title[:200], 'matched_by': sorted(matches[other])}
            for other in ordered[:5]]}
    return result


@router.post("/{feed_id}/refresh", response_model=RefreshResult)
def refresh_feed(feed_id: str, session: Session = Depends(session_for_request)):
    return refresh_feed_with_lease(feed_id, session)


def refresh_feed_with_lease(feed_id: str, session: Session, lease_token: str | None = None, *, clock=utc_now, pre_fetch=None, pre_apply=None, before_commit=None):
    feed = get_feed(session, feed_id)
    if not feed.enabled:
        raise HTTPException(status_code=409, detail="Pozastavený zdroj nelze načíst.")
    if pre_fetch is not None: pre_fetch(session)
    url, etag, last_modified, version = feed.url, feed.etag, feed.last_modified, feed.updated_at
    # Release the read transaction while the untrusted server is contacted.
    session.rollback()
    try:
        response = fetch_feed(url, etag=etag, last_modified=last_modified)
        if response.status == 304 and not (etag or last_modified):
            raise FetchError("Zdroj bez předchozí značky vrátil odpověď beze změny.")
        parsed = parse_feed(response.body, response.final_url) if response.status == 200 else []
    except (FetchError, FeedParseError) as exc:
        # A previous failure must not overwrite a newer successful refresh or
        # edit. Keep updated_at unchanged so diagnostics do not invalidate a
        # concurrent successful refresh of the same source version.
        try:
            session.execute(text('BEGIN IMMEDIATE'))
            conditions = [
                Feed.id == feed_id, Feed.enabled.is_(True), Feed.url == url, Feed.updated_at == version,
            ]
            if lease_token is not None:
                conditions.append(Feed.refresh_lease_token == lease_token)
                conditions.append(Feed.refresh_lease_until > clock())
            session.execute(update(Feed).where(*conditions).values(
                last_refresh_error=str(exc)[:500], updated_at=Feed.updated_at))
            session.commit()
        except SQLAlchemyError:
            session.rollback()
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    session.execute(text("BEGIN IMMEDIATE"))
    feed = session.get(Feed, feed_id, populate_existing=True)
    if feed is None:
        raise HTTPException(status_code=404, detail="Zdroj byl během načítání smazán.")
    if lease_token is not None and (feed.refresh_lease_token != lease_token
                                    or feed.refresh_lease_until is None
                                    or feed.refresh_lease_until <= clock()):
        raise HTTPException(status_code=409, detail="Platnost plánovaného načítání vypršela nebo je převzal jiný proces.")
    if not feed.enabled or feed.url != url or feed.updated_at != version:
        raise HTTPException(status_code=409, detail="Zdroj se během načítání změnil. Zkuste to znovu.")
    if pre_apply is not None: pre_apply(session)
    added = updated = conflicts = auto_selected = 0
    new_ids: set[str] = set()
    changed_ids: set[str] = set()
    stale_ids: set[str] = set()
    refreshed_at = utc_now()
    selection_rule = session.get(FeedSelectionRule, feed_id)
    observed_at = time_text(refreshed_at)
    existing_matches = []
    for entry in parsed:
        comparisons = [Article.identity_key == entry.identity_key]
        if entry.external_id:
            comparisons.append(Article.external_id == entry.external_id)
        if entry.url:
            comparisons.append(Article.url == entry.url)
        existing_matches.append(list(session.scalars(select(Article).where(Article.feed_id == feed_id, or_(*comparisons)))))
    batch_conflicts = _batch_conflicts(parsed, existing_matches)
    assigned_keys = assigned_observation_keys(session, feed_id)
    for index, entry in enumerate(parsed):
        matches = existing_matches[index]
        assignment_overlap = any((kind, value) in assigned_keys for kind, value in (
            ('identity_key', entry.identity_key), ('external_id', entry.external_id), ('url', entry.url)) if value)
        if len(matches) > 1 or index in batch_conflicts or assignment_overlap:
            # Preserve the ambiguous input and matched revisions; a user can
            # explicitly skip only this exact observation, without merging.
            conflicts += int(record_conflict(session, feed_id, entry, matches, observed_at,
                                             batch_peers=batch_conflicts.get(index)))
            continue
        if matches:
            article = matches[0]
            previous = ensure_current_revision(session, article)
            article.external_id = entry.external_id or article.external_id
            # The observation is authoritative even when its link is absent
            # or rejected. Retaining an older URL would make stale source
            # provenance appear current and leave a prior selection valid.
            article.url = entry.url
            article.title = entry.title
            article.summary = entry.summary
            article.published_at = entry.published_at
            updated += 1
        else:
            article = Article(feed_id=feed_id, identity_key=entry.identity_key,
                              external_id=entry.external_id, url=entry.url,
                              title=entry.title, summary=entry.summary, published_at=entry.published_at)
            session.add(article)
            added += 1
        article.image_url = entry.image_url
        # The revision needs the persisted article identifier.
        session.flush()
        current = ensure_current_revision(session, article)
        if matches and article.id not in new_ids and current.id != previous.id:
            changed_ids.add(article.id)
            decision = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article.id)
                                      .order_by(ArticleDecision.sequence.desc()).limit(1))
            if decision and decision.decision == 'selected' and decision.revision_id == previous.id:
                stale_ids.add(article.id)
        if not matches:
            new_ids.add(article.id)
            auto_selected += int(select_new_article(session, selection_rule, article, current.id, refreshed_at))
    # Validators from a redirected host must not be sent to the original host.
    if conflicts:
        # A partial refresh must be fetched again even if the source has not
        # changed; otherwise a 304 would hide entries we could not match.
        feed.etag = feed.last_modified = None
    elif _origin(url) == _origin(response.final_url):
        if response.status == 200:
            feed.etag, feed.last_modified = response.etag, response.last_modified
        else:
            feed.etag = response.etag or feed.etag
            feed.last_modified = response.last_modified or feed.last_modified
    else:
        feed.etag = feed.last_modified = None
    feed.last_fetched_at = refreshed_at
    if response.status == 200:
        feed.last_refresh_conflicts = conflicts
        feed.last_refresh_batch = refreshed_at
    feed.last_refresh_error = None
    feed.refresh_failures = 0
    if feed.enabled and feed.refresh_interval_minutes:
        feed.next_refresh_at = feed.last_fetched_at + timedelta(minutes=feed.refresh_interval_minutes)
    # Parsing and applying a large batch can outlive the lease even though it
    # was still valid when the write transaction began. Discard the entire
    # batch before commit in that case; the scheduler records the timeout.
    if lease_token is not None and (feed.refresh_lease_until is None or feed.refresh_lease_until <= clock()):
        session.rollback()
        raise HTTPException(status_code=409, detail="Platnost plánovaného načítání během zpracování vypršela.")
    result = RefreshResult(added=added, auto_selected=auto_selected, updated=updated, changed=len(changed_ids), selections_stale=len(stale_ids),
                           conflicts=conflicts, unchanged=response.status == 304)
    if before_commit is not None: before_commit(session, result)
    session.commit()
    return result
