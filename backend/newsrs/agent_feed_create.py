"""Idempotent agent source creation; automatic refresh is scheduled separately."""
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from pydantic import ConfigDict, field_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from newsrs.alert_history import timestamp
from newsrs.feeds import FeedCreate
from newsrs.models import Feed, utc_now
from newsrs.music_styles import canonical_id

MAX_RECEIPTS = 100000

class Create(FeedCreate):
    model_config = ConfigDict(extra='forbid', strict=True)
    request_id: str
    _id = field_validator('request_id')(canonical_id)

class Receipt(Create):
    created_at: str
    _time = field_validator('created_at')(timestamp)


def _row(session, identifier):
    return session.execute(text('SELECT * FROM agent_feed_creations WHERE id=:id'), {'id':identifier}).mappings().one_or_none()


def _view(row):
    receipt = Receipt(request_id=row['id'], title=row['title'], url=row['url'], created_at=row['created_at'])
    if (receipt.request_id, receipt.title, receipt.url, receipt.created_at) != (row['id'], row['title'], row['url'], row['created_at']):
        raise ValueError('Invalid receipt')
    return receipt


def lookup(identifier, session):
    try: canonical_id(identifier)
    except ValueError: raise HTTPException(422, 'Neplatný identifikátor.') from None
    row = _row(session, identifier)
    if row is None: raise HTTPException(404, 'Potvrzení nebylo nalezeno.')
    return _view(row)


def create(data: Create, session):
    session.execute(text('BEGIN IMMEDIATE'))
    old = _row(session, data.request_id)
    if old:
        if (old['title'], old['url']) != (data.title, data.url):
            raise HTTPException(409, 'Identifikátor již patří jinému požadavku.')
        result = _view(old); session.commit(); return result
    if session.execute(text('SELECT count(*) FROM agent_feed_creations')).scalar_one() >= MAX_RECEIPTS:
        raise HTTPException(409, 'Historie požadavků je plná.')
    if session.get(Feed, data.request_id) or session.scalar(select(Feed.id).where(Feed.url == data.url)):
        raise HTTPException(409, 'Zdroj s touto adresou nebo identifikátorem již existuje.')
    stamp = timestamp(datetime.now(timezone.utc).isoformat())
    session.add(Feed(id=data.request_id, title=data.title, url=data.url, enabled=True,
                     refresh_interval_minutes=10, next_refresh_at=utc_now() + timedelta(minutes=10)))
    try:
        session.flush()
        session.execute(text('INSERT INTO agent_feed_creations(id,title,url,created_at) VALUES(:id,:title,:url,:stamp)'),
                        {'id':data.request_id,'title':data.title,'url':data.url,'stamp':stamp})
        result = _view(_row(session, data.request_id))
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(409, 'Zdroj s touto adresou nebo identifikátorem již existuje.') from exc
    return result


def validate_backup(db):
    rows = db.execute('SELECT * FROM agent_feed_creations LIMIT ?', (MAX_RECEIPTS + 1,)).fetchall()
    if len(rows) > MAX_RECEIPTS: raise ValueError('Too many receipts')
    for row in rows:
        item = _view(row)
        if (item.request_id, item.title, item.url, item.created_at) != (row['id'], row['title'], row['url'], row['created_at']):
            raise ValueError('Invalid receipt')
