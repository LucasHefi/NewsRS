"""Preserve ambiguous RSS observations and explicit decisions, without merging articles."""
from hashlib import sha256
from datetime import datetime
import json
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from newsrs.article_revisions import ensure_current_revision, latest_revision
from newsrs.feed_conflict_assignment_schema import assignment_guard, creation_guard
from newsrs.feeds import get_feed, session_for_request
from newsrs.models import Article, ArticleDecision, ArticleRevision, Feed, utc_now

router = APIRouter(prefix='/api/v1/feeds', tags=['feeds'])
MAX_RECORDS_PER_FEED = 5000


def time_text(value):
    return value.isoformat(timespec='microseconds').replace('+00:00', 'Z')


def assigned_observation_keys(session, feed_id):
    """Do not silently rematch later changes to an explicitly reviewed identity."""
    rows = session.execute(text('''SELECT r.snapshot FROM feed_conflict_records r
        JOIN feed_conflict_assignments a ON a.id=r.active_assignment_id AND a.conflict_id=r.id
        WHERE r.feed_id=:feed AND r.ignored_at IS NOT NULL'''), {'feed': feed_id})
    keys = set()
    for row in rows:
        item = json.loads(row[0])['item']
        for kind in ('identity_key', 'external_id', 'url'):
            if item[kind]:
                keys.add((kind, item[kind]))
    return keys


def record_conflict(session, feed_id, entry, matches, timestamp, *, batch_peers=None):
    """Capture immutable input and matching revisions inside the refresh transaction."""
    candidates = []
    for article in sorted(matches, key=lambda item: item.id):
        revision = ensure_current_revision(session, article)
        matched_by = []
        if article.identity_key == entry.identity_key: matched_by.append('identity')
        if entry.external_id and article.external_id == entry.external_id: matched_by.append('external_id')
        if entry.url and article.url == entry.url: matched_by.append('url')
        candidates.append({'id': article.id, 'revision_id': revision.id, 'title': article.title,
                           'url': article.url, 'external_id': article.external_id, 'matched_by': matched_by})
    snapshot = {'item': {'identity_key': entry.identity_key, 'title': entry.title, 'url': entry.url,
                         'external_id': entry.external_id, 'summary': entry.summary,
                         'published_at': time_text(entry.published_at) if entry.published_at else None},
                'candidates': candidates}
    if batch_peers:
        snapshot['batch_peers'] = batch_peers
    payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    if len(payload) > 65536:
        raise HTTPException(507, 'Sporná položka je příliš rozsáhlá k uložení; obnova nebyla uložena.')
    assignment = session.execute(text('''SELECT r.id FROM feed_conflict_records AS r
        JOIN feed_conflict_assignments AS a ON a.id = r.active_assignment_id
        WHERE r.feed_id=:feed AND r.ignored_at IS NOT NULL AND a.guard_fingerprint IN (:guard,:creation_guard)
        AND a.conflict_id=r.id LIMIT 1'''),
        {'feed': feed_id, 'guard': assignment_guard(snapshot),
         'creation_guard': creation_guard(snapshot) if len(candidates) == 1 else ''}).mappings().first()
    if assignment:
        session.execute(text('UPDATE feed_conflict_records SET last_seen=:now WHERE id=:id'),
                        {'now': timestamp, 'id': assignment['id']})
        return False
    fingerprint = sha256(payload.encode('utf-8')).hexdigest()
    row = session.execute(text('SELECT id,ignored_at FROM feed_conflict_records WHERE feed_id=:feed AND fingerprint=:fingerprint'),
                          {'feed': feed_id, 'fingerprint': fingerprint}).mappings().first()
    if row:
        session.execute(text('UPDATE feed_conflict_records SET last_seen=:now WHERE id=:id'), {'now': timestamp, 'id': row['id']})
        return row['ignored_at'] is None
    count = session.execute(text('SELECT count(*) FROM feed_conflict_records WHERE feed_id=:feed'), {'feed': feed_id}).scalar_one()
    if count >= MAX_RECORDS_PER_FEED:
        raise HTTPException(507, 'Limit záznamů sporných položek zdroje byl dosažen; obnova nebyla uložena.')
    session.execute(text('''INSERT INTO feed_conflict_records (id,feed_id,fingerprint,snapshot,first_seen,last_seen)
        VALUES (:id,:feed,:fingerprint,:snapshot,:now,:now)'''),
        {'id': str(uuid4()), 'feed': feed_id, 'fingerprint': fingerprint, 'snapshot': payload, 'now': timestamp})
    return True


class ConflictDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    action: Literal['skip', 'reopen']
    expected_state: Literal['pending', 'skipped', 'assigned']


class AssignmentInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    article_id: str = Field(min_length=36, max_length=36)
    expected_revision_id: str = Field(min_length=36, max_length=36)


class CreateArticleInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_state: Literal['pending']


def _view(row):
    state = 'assigned' if row['active_assignment_id'] else 'skipped' if row['ignored_at'] else 'pending'
    snapshot = json.loads(row['snapshot'])
    return {'id': row['id'], 'snapshot': snapshot, 'first_seen': row['first_seen'],
            'last_seen': row['last_seen'], 'state': state,
            'skipped_at': row['ignored_at'] if state == 'skipped' else None,
            'assignment': {'article_id': row['assigned_article_id'], 'revision_id': row['assigned_revision_id'],
                           'created_at': row['ignored_at'], 'created_article': not snapshot['candidates']} if state == 'assigned' else None}


@router.get('/{feed_id}/conflicts')
def list_conflicts(feed_id: str, response: Response, state: Literal['pending', 'skipped', 'assigned'] = 'pending',
                   offset: int = Query(default=0, ge=0, le=1000000), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN'))
    feed = get_feed(session, feed_id)
    clause = {'pending': 'r.ignored_at IS NULL', 'skipped': 'r.ignored_at IS NOT NULL AND r.active_assignment_id IS NULL',
              'assigned': 'r.active_assignment_id IS NOT NULL'}[state]
    rows = session.execute(text(f'''SELECT r.id,r.snapshot,r.first_seen,r.last_seen,r.ignored_at,r.active_assignment_id,
        a.article_id AS assigned_article_id,a.result_revision_id AS assigned_revision_id
        FROM feed_conflict_records r LEFT JOIN feed_conflict_assignments a ON a.id=r.active_assignment_id
        WHERE r.feed_id=:feed AND {clause} ORDER BY r.last_seen DESC,r.id LIMIT 51 OFFSET :offset'''),
        {'feed': feed_id, 'offset': offset}).mappings().all()
    items = []
    for row in rows[:50]:
        view = _view(row)
        if state == 'pending' and not view['snapshot']['candidates']:
            view['creation_available'] = bool(
                feed.last_refresh_batch is not None and row['last_seen'] == time_text(feed.last_refresh_batch)
                and not _matching_articles(session, feed_id, view['snapshot']['item']))
        items.append(view)
    return {'items': items, 'next_offset': offset + 50 if len(rows) > 50 and offset + 50 <= 1000000 else None}


def _revision_view(revision):
    return {'id': revision.id, 'sequence': revision.sequence, 'title': revision.title,
            'summary': revision.summary, 'url': revision.url, 'external_id': revision.external_id,
            'published_at': revision.published_at, 'captured_at': revision.captured_at,
            'inferred': revision.inferred}


def _matching_articles(session, feed_id, item):
    conditions = [Article.identity_key == item['identity_key']]
    if item['external_id']: conditions.append(Article.external_id == item['external_id'])
    if item['url']: conditions.append(Article.url == item['url'])
    return list(session.scalars(select(Article).where(Article.feed_id == feed_id, or_(*conditions))))


def _assignment_proposal(session, feed, row, snapshot, article):
    """Check the entire captured match set and explain fields that cannot be adopted."""
    item = snapshot['item']
    matches = _matching_articles(session, feed.id, item)
    expected = {candidate['id']: candidate['revision_id'] for candidate in snapshot['candidates']}
    unchanged = {match.id for match in matches} == set(expected)
    for match in matches:
        latest = latest_revision(session, match.id)
        if latest is None or latest.id != expected.get(match.id):
            unchanged = False
    recent = feed.last_refresh_batch is not None and row['last_seen'] == time_text(feed.last_refresh_batch)
    owners = {key: next((match.id for match in matches if getattr(match, key) == item[key]), None)
              for key in ('external_id', 'url') if item[key]}
    blocked = {key: bool(item[key] and owners.get(key) not in (None, article.id))
               for key in ('external_id', 'url')}
    proposal = {key: (None if blocked[key] else item[key] or getattr(article, key))
                for key in ('external_id', 'url')}
    proposal.update({'title': item['title'], 'summary': item['summary'], 'published_at': item['published_at']})
    return {'available': row['ignored_at'] is None and recent and unchanged and article.id in expected,
            'latest_observation': recent, 'candidates_unchanged': unchanged,
            'blocked_url': blocked['url'], 'blocked_external_id': blocked['external_id'],
            'result': proposal}


@router.get('/{feed_id}/conflicts/{conflict_id}/candidates/{article_id}')
def conflict_candidate(feed_id: str, conflict_id: str, article_id: str, response: Response,
                       session: Session = Depends(session_for_request)):
    """Read the captured revision and current state, without altering evidence."""
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN'))
    return conflict_candidate_locked(feed_id, conflict_id, article_id, session)


def conflict_candidate_locked(feed_id, conflict_id, article_id, session):
    row = session.execute(text('SELECT snapshot,last_seen,ignored_at FROM feed_conflict_records WHERE feed_id=:feed AND id=:id'),
                          {'feed': feed_id, 'id': conflict_id}).mappings().first()
    if row is None:
        raise HTTPException(404, 'Sporná položka nebyla nalezena.')
    snapshot = json.loads(row['snapshot'])
    candidate = next((item for item in snapshot['candidates'] if item['id'] == article_id), None)
    if candidate is None:
        raise HTTPException(404, 'Uložená zpráva nepatří k této sporné položce.')
    article = session.get(Article, article_id)
    captured = session.get(ArticleRevision, candidate['revision_id'])
    if article is None or article.feed_id != feed_id or captured is None or captured.article_id != article_id:
        raise HTTPException(409, 'Uložené znění zprávy není dostupné. Prověřte integritu dat.')
    current = latest_revision(session, article_id)
    if current is None:
        raise HTTPException(409, 'Aktuální znění zprávy není dostupné. Prověřte integritu dat.')
    decision = session.scalar(select(ArticleDecision).where(ArticleDecision.article_id == article_id)
                              .order_by(ArticleDecision.sequence.desc()).limit(1))
    feed = session.get(Feed, feed_id)
    if feed is None:
        raise HTTPException(404, 'Zdroj nebyl nalezen.')
    return {'captured': _revision_view(captured), 'current': _revision_view(current),
            'changed_since_capture': current.id != captured.id,
            'decision': decision.decision if decision else None,
            'decision_stale': bool(decision and decision.revision_id != current.id),
            'assignment_proposal': _assignment_proposal(session, feed, row, snapshot, article)}


def _update_conflict_count(session, feed):
    if feed.last_refresh_batch is not None:
        feed.last_refresh_conflicts = session.execute(text('''SELECT count(*) FROM feed_conflict_records
            WHERE feed_id=:feed AND ignored_at IS NULL AND last_seen=:seen'''),
            {'feed': feed.id, 'seen': time_text(feed.last_refresh_batch)}).scalar_one()


@router.post('/{feed_id}/conflicts/{conflict_id}/create-article')
def create_article_from_conflict(feed_id: str, conflict_id: str, data: CreateArticleInput, response: Response,
                                 session: Session = Depends(session_for_request)):
    """Create only from a still-current observation with no matching article."""
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    result = create_article_locked(feed_id, conflict_id, session)
    session.commit()
    return result


def create_article_locked(feed_id, conflict_id, session):
    feed = session.get(Feed, feed_id)
    row = session.execute(text('SELECT snapshot,last_seen,ignored_at FROM feed_conflict_records WHERE id=:id AND feed_id=:feed'),
                          {'id': conflict_id, 'feed': feed_id}).mappings().first()
    if feed is None or row is None:
        raise HTTPException(404, 'Sporná položka nebyla nalezena.')
    snapshot = json.loads(row['snapshot'])
    if (row['ignored_at'] is not None or snapshot['candidates']
            or feed.last_refresh_batch is None or row['last_seen'] != time_text(feed.last_refresh_batch)
            or _matching_articles(session, feed_id, snapshot['item'])):
        raise HTTPException(409, 'Položka nebo odpovídající zprávy se změnily. Načtěte zdroj a položky znovu.')
    item = snapshot['item']
    article = Article(feed_id=feed_id, identity_key=item['identity_key'], external_id=item['external_id'],
                      url=item['url'], title=item['title'], summary=item['summary'],
                      published_at=datetime.fromisoformat(item['published_at'].replace('Z', '+00:00')) if item['published_at'] else None)
    session.add(article)
    session.flush()
    revision = ensure_current_revision(session, article)
    snapshot['candidates'] = [{'id': article.id, 'revision_id': revision.id}]
    assignment_id, now = str(uuid4()), time_text(utc_now())
    session.execute(text('''INSERT INTO feed_conflict_assignments
        (id,conflict_id,article_id,previous_revision_id,result_revision_id,guard_fingerprint,created_at)
        VALUES (:id,:conflict,:article,:revision,:revision,:guard,:now)'''),
        {'id': assignment_id, 'conflict': conflict_id, 'article': article.id,
         'revision': revision.id, 'guard': creation_guard(snapshot), 'now': now})
    session.execute(text('UPDATE feed_conflict_records SET ignored_at=:now,active_assignment_id=:assignment WHERE id=:id'),
                    {'now': now, 'assignment': assignment_id, 'id': conflict_id})
    _update_conflict_count(session, feed)
    feed.etag = feed.last_modified = None
    return {'id': conflict_id, 'state': 'assigned', 'article_id': article.id,
            'revision_id': revision.id, 'last_refresh_conflicts': feed.last_refresh_conflicts}


@router.post('/{feed_id}/conflicts/{conflict_id}/assign')
def assign_conflict(feed_id: str, conflict_id: str, data: AssignmentInput, response: Response,
                    session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    result = assign_conflict_locked(feed_id, conflict_id, data, session)
    session.commit()
    return result


def assign_conflict_locked(feed_id, conflict_id, data, session):
    feed = session.get(Feed, feed_id)
    row = session.execute(text('SELECT snapshot,last_seen,ignored_at FROM feed_conflict_records WHERE id=:id AND feed_id=:feed'),
                          {'id': conflict_id, 'feed': feed_id}).mappings().first()
    if feed is None or row is None:
        raise HTTPException(404, 'Sporná položka nebyla nalezena.')
    snapshot = json.loads(row['snapshot'])
    candidate = next((c for c in snapshot['candidates'] if c['id'] == data.article_id), None)
    article = session.get(Article, data.article_id)
    if candidate is None or article is None or article.feed_id != feed_id:
        raise HTTPException(404, 'Zvolená zpráva není kandidátem této položky.')
    if candidate['revision_id'] != data.expected_revision_id:
        raise HTTPException(409, 'Zvolené znění neodpovídá zachycenému podkladu.')
    proposal = _assignment_proposal(session, feed, row, snapshot, article)
    if not proposal['available']:
        raise HTTPException(409, 'Položka nebo odpovídající zprávy se změnily. Načtěte zdroj a porovnání znovu.')
    previous = latest_revision(session, article.id)
    result = proposal['result']
    article.title, article.summary = result['title'], result['summary']
    article.external_id, article.url = result['external_id'], result['url']
    article.published_at = datetime.fromisoformat(result['published_at'].replace('Z', '+00:00')) if result['published_at'] else None
    session.flush()
    revision = ensure_current_revision(session, article)
    # The captured item and its peer group must be identical on a later fetch,
    # and every candidate must still have exactly the revision reviewed here.
    snapshot['candidates'] = [{**c, 'revision_id': revision.id if c['id'] == article.id else c['revision_id']}
                              for c in snapshot['candidates']]
    assignment_id = str(uuid4())
    now = time_text(utc_now())
    session.execute(text('''INSERT INTO feed_conflict_assignments
        (id,conflict_id,article_id,previous_revision_id,result_revision_id,guard_fingerprint,created_at)
        VALUES (:id,:conflict,:article,:previous,:result,:guard,:now)'''),
        {'id': assignment_id, 'conflict': conflict_id, 'article': article.id, 'previous': previous.id,
         'result': revision.id, 'guard': assignment_guard(snapshot), 'now': now})
    session.execute(text('UPDATE feed_conflict_records SET ignored_at=:now,active_assignment_id=:assignment WHERE id=:id'),
                    {'now': now, 'assignment': assignment_id, 'id': conflict_id})
    _update_conflict_count(session, feed)
    feed.etag = feed.last_modified = None
    return {'id': conflict_id, 'state': 'assigned', 'article_id': article.id, 'revision_id': revision.id,
            'last_refresh_conflicts': feed.last_refresh_conflicts}


@router.post('/{feed_id}/conflicts/{conflict_id}/decision')
def decide_conflict(feed_id: str, conflict_id: str, data: ConflictDecision, response: Response,
                    session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    result = decide_conflict_locked(feed_id, conflict_id, data, session)
    session.commit()
    return result


def decide_conflict_locked(feed_id, conflict_id, data, session):
    feed = session.get(Feed, feed_id)
    row = session.execute(text('SELECT id,ignored_at,active_assignment_id FROM feed_conflict_records WHERE id=:id AND feed_id=:feed'),
                          {'id': conflict_id, 'feed': feed_id}).mappings().first()
    if feed is None or row is None:
        raise HTTPException(404, 'Sporná položka nebyla nalezena.')
    state = 'assigned' if row['active_assignment_id'] else 'skipped' if row['ignored_at'] else 'pending'
    target = 'skipped' if data.action == 'skip' else 'pending'
    if (state != data.expected_state or (data.action == 'skip' and state != 'pending')
            or (data.action == 'reopen' and state not in ('skipped', 'assigned'))):
        raise HTTPException(409, 'Stav položky se změnil. Načtěte seznam znovu.')
    now = time_text(utc_now())
    session.execute(text('UPDATE feed_conflict_records SET ignored_at=:ignored,active_assignment_id=NULL WHERE id=:id'),
                    {'ignored': now if target == 'skipped' else None, 'id': conflict_id})
    session.execute(text('INSERT INTO feed_conflict_decisions (id,conflict_id,action,created_at) VALUES (:id,:conflict,:action,:now)'),
                    {'id': str(uuid4()), 'conflict': conflict_id, 'action': data.action, 'now': now})
    # Only the current full-fetch count can be adjusted; older observations
    # remain visible independently until reviewed.
    _update_conflict_count(session, feed)
    if target == 'pending':
        # Reconsidering a currently present item must cause a fresh full fetch.
        feed.etag = feed.last_modified = None
    return {'id': conflict_id, 'state': target, 'last_refresh_conflicts': feed.last_refresh_conflicts}
