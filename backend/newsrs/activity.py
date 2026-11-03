"""Read-only timeline built from existing editorial and workflow records.

This is not a security audit: the current local application has no actors or
security event journal. Only explicitly selected fields are returned.
"""
import base64
import binascii
import json
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session

from newsrs.feeds import session_for_request
from newsrs.models import (ArticleDecision, ArticleRevision, GenerationJob, GenerationJobEvent,
                           LyricRevision, MusicArtifact, PlaylistEvent, TrackDecision)
from newsrs.tracks import _canonical

router = APIRouter(prefix='/api/v1/activity', tags=['activity'])
Category = Literal['all', 'article', 'lyric', 'music', 'playlist']

# Each source has a unique UUID and an immutable event timestamp. Titles are
# selected explicitly; bodies, provider prompts, URLs and tokens never enter
# the response. A historic article decision can lack a linked revision.
def _sources():
    return (
        ('article', ArticleDecision, ArticleDecision.article_id, ArticleDecision.decision,
         ArticleDecision.sequence, ArticleRevision.title,
         lambda q: q.outerjoin(ArticleRevision, ArticleDecision.revision_id == ArticleRevision.id)),
        ('lyric', LyricRevision, LyricRevision.document_id, LyricRevision.status,
         LyricRevision.sequence, LyricRevision.title, lambda q: q),
        ('music_job', GenerationJobEvent, GenerationJobEvent.job_id, GenerationJobEvent.event,
         GenerationJobEvent.sequence, LyricRevision.title,
         lambda q: q.join(GenerationJob, GenerationJobEvent.job_id == GenerationJob.id)
                    .join(LyricRevision, GenerationJob.lyric_revision_id == LyricRevision.id)),
        ('music_review', TrackDecision, TrackDecision.artifact_id, TrackDecision.decision,
         TrackDecision.sequence, LyricRevision.title,
         lambda q: q.join(MusicArtifact, TrackDecision.artifact_id == MusicArtifact.id)
                    .join(GenerationJob, MusicArtifact.job_id == GenerationJob.id)
                    .join(LyricRevision, GenerationJob.lyric_revision_id == LyricRevision.id)),
        ('playlist', PlaylistEvent, PlaylistEvent.artifact_id, PlaylistEvent.action,
         PlaylistEvent.revision, None, lambda q: q),
    )

KINDS = {source[0] for source in _sources()}


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _cursor_encode(event: dict, category: str) -> str:
    raw = json.dumps({'v': 1, 'at': event['at'], 'kind': event['kind'], 'id': event['id'], 'category': category},
                     separators=(',', ':')).encode('ascii')
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _cursor_decode(value: str, category: str):
    try:
        if not value or len(value) > 512:
            raise ValueError
        raw = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
        data = json.loads(raw)
        if not isinstance(data, dict) or set(data) != {'v', 'at', 'kind', 'id', 'category'} or type(data['v']) is not int or data['v'] != 1:
            raise ValueError
        if data['category'] != category or data['kind'] not in KINDS or not isinstance(data['id'], str) or not _canonical(data['id']):
            raise ValueError
        if not isinstance(data['at'], str):
            raise ValueError
        stamp = datetime.fromisoformat(data['at'].replace('Z', '+00:00'))
        if stamp.tzinfo is None or _stamp(stamp) != data['at']:
            raise ValueError
        return stamp, data['kind'], data['id']
    except (ValueError, TypeError, KeyError, UnicodeDecodeError, OverflowError, binascii.Error, json.JSONDecodeError):
        raise HTTPException(422, 'Neplatná pozice v historii.') from None


@router.get('')
def activity(response: Response, category: Category = 'all', limit: int = Query(default=30, ge=1, le=100),
             cursor: str | None = Query(default=None, max_length=512), session: Session = Depends(session_for_request)):
    response.headers['Cache-Control'] = 'private, no-store'
    boundary = _cursor_decode(cursor, category) if cursor is not None else None
    session.execute(text('BEGIN'))
    collected = []
    for kind, model, subject, action, sequence, title, join in _sources():
        if category != 'all' and category != ('music' if kind.startswith('music_') else kind):
            continue
        columns = [model.id, model.created_at, subject, action, sequence]
        if title is not None:
            columns.append(title)
        query = join(select(*columns).select_from(model))
        if boundary:
            stamp, previous_kind, previous_id = boundary
            if kind < previous_kind:
                query = query.where(model.created_at <= stamp)
            elif kind > previous_kind:
                query = query.where(model.created_at < stamp)
            else:
                query = query.where(or_(model.created_at < stamp,
                                        and_(model.created_at == stamp, model.id < previous_id)))
        query = query.order_by(model.created_at.desc(), model.id.desc()).limit(limit + 1)
        for row in session.execute(query):
            collected.append({'id': row[0], 'at': _stamp(row[1]), 'kind': kind,
                              'subject_id': row[2], 'action': row[3], 'sequence': row[4],
                              'title': row[5] if title is not None else None})
    collected.sort(key=lambda item: (item['at'], item['kind'], item['id']), reverse=True)
    page = collected[:limit]
    next_cursor = _cursor_encode(page[-1], category) if len(collected) > limit else None
    return {'events': page, 'next_cursor': next_cursor}
