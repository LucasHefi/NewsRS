"""Preserve ambiguous RSS observations and explicit decisions, without merging articles."""
from hashlib import sha256
import json
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.orm import Session

from newsrs.article_revisions import ensure_current_revision
from newsrs.feeds import get_feed, session_for_request
from newsrs.models import Feed, utc_now

router = APIRouter(prefix='/api/v1/feeds', tags=['feeds'])
MAX_RECORDS_PER_FEED = 5000


def time_text(value):
    return value.isoformat(timespec='microseconds').replace('+00:00', 'Z')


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
    expected_state: Literal['pending', 'skipped']


def _view(row):
    return {'id': row['id'], 'snapshot': json.loads(row['snapshot']), 'first_seen': row['first_seen'],
            'last_seen': row['last_seen'], 'state': 'skipped' if row['ignored_at'] else 'pending',
            'skipped_at': row['ignored_at']}


@router.get('/{feed_id}/conflicts')
def list_conflicts(feed_id: str, response: Response, state: Literal['pending', 'skipped'] = 'pending',
                   offset: int = Query(default=0, ge=0, le=1000000), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN'))
    get_feed(session, feed_id)
    clause = 'ignored_at IS NULL' if state == 'pending' else 'ignored_at IS NOT NULL'
    rows = session.execute(text(f'''SELECT id,snapshot,first_seen,last_seen,ignored_at FROM feed_conflict_records
        WHERE feed_id=:feed AND {clause} ORDER BY last_seen DESC,id LIMIT 51 OFFSET :offset'''),
        {'feed': feed_id, 'offset': offset}).mappings().all()
    return {'items': [_view(row) for row in rows[:50]], 'next_offset': offset + 50 if len(rows) > 50 and offset + 50 <= 1000000 else None}


@router.post('/{feed_id}/conflicts/{conflict_id}/decision')
def decide_conflict(feed_id: str, conflict_id: str, data: ConflictDecision, response: Response,
                    session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'no-store'
    session.execute(text('BEGIN IMMEDIATE'))
    feed = session.get(Feed, feed_id)
    row = session.execute(text('SELECT id,ignored_at FROM feed_conflict_records WHERE id=:id AND feed_id=:feed'),
                          {'id': conflict_id, 'feed': feed_id}).mappings().first()
    if feed is None or row is None:
        raise HTTPException(404, 'Sporná položka nebyla nalezena.')
    state = 'skipped' if row['ignored_at'] else 'pending'
    target = 'skipped' if data.action == 'skip' else 'pending'
    if state != data.expected_state or state == target:
        raise HTTPException(409, 'Stav položky se změnil. Načtěte seznam znovu.')
    now = time_text(utc_now())
    session.execute(text('UPDATE feed_conflict_records SET ignored_at=:ignored WHERE id=:id'),
                    {'ignored': now if target == 'skipped' else None, 'id': conflict_id})
    session.execute(text('INSERT INTO feed_conflict_decisions (id,conflict_id,action,created_at) VALUES (:id,:conflict,:action,:now)'),
                    {'id': str(uuid4()), 'conflict': conflict_id, 'action': data.action, 'now': now})
    # Only the current full-fetch count can be adjusted; older observations
    # remain visible independently until reviewed.
    if feed.last_refresh_batch is not None:
        feed.last_refresh_conflicts = session.execute(text('''SELECT count(*) FROM feed_conflict_records
            WHERE feed_id=:feed AND ignored_at IS NULL AND last_seen=:seen'''),
            {'feed': feed_id, 'seen': time_text(feed.last_refresh_batch)}).scalar_one()
    if target == 'pending':
        # Reconsidering a currently present item must cause a fresh full fetch.
        feed.etag = feed.last_modified = None
    session.commit()
    return {'id': conflict_id, 'state': target, 'last_refresh_conflicts': feed.last_refresh_conflicts}
