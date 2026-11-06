"""Opt-in, leased feed refreshes with bounded retry delays."""
from datetime import timedelta
import logging
from pathlib import Path
import threading
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.models import Feed, utc_now
from newsrs.refresh import refresh_feed_with_lease

POLL_SECONDS = 30
LEASE_SECONDS = 90
MAX_BACKOFF_SECONDS = 24 * 3600
logger = logging.getLogger("newsrs.scheduler")


def claim_due(engine, now):
    with Session(engine) as session:
        session.execute(text("BEGIN IMMEDIATE"))
        feed = session.scalar(select(Feed).where(
            Feed.enabled.is_(True), Feed.refresh_interval_minutes.is_not(None), Feed.next_refresh_at <= now,
            or_(Feed.refresh_lease_until.is_(None), Feed.refresh_lease_until <= now),
        ).order_by(Feed.next_refresh_at, Feed.id).limit(1))
        if feed is None:
            session.rollback()
            return None
        feed.refresh_lease_token = str(uuid4())
        feed.refresh_lease_until = now + timedelta(seconds=LEASE_SECONDS)
        session.flush()
        result = (feed.id, feed.refresh_lease_token, feed.updated_at)
        session.commit()
        return result


def finish_claim(engine, feed_id, token, now, error=None, *, conflict=False, expected_version=None):
    with Session(engine) as session:
        session.execute(text("BEGIN IMMEDIATE"))
        feed = session.get(Feed, feed_id)
        if feed is None or feed.refresh_lease_token != token:
            session.rollback()
            return
        # Once expired, never publish the old request's result or error.  If
        # nobody has claimed it in the meantime, record only the expiry and
        # apply the usual backoff so a slow source cannot monopolize the loop.
        if feed.refresh_lease_until is None or feed.refresh_lease_until <= now:
            error = "Plánované načítání překročilo časový limit. Další pokus byl odložen."
            conflict = False
        feed.refresh_lease_until = feed.refresh_lease_token = None
        if (error is not None and feed.enabled and feed.refresh_interval_minutes
                and (expected_version is None or feed.updated_at == expected_version)):
            if conflict:
                # Another edit or refresh won the race; preserve its successful schedule.
                if feed.next_refresh_at is None or feed.next_refresh_at <= now:
                    feed.next_refresh_at = now + timedelta(minutes=feed.refresh_interval_minutes)
            else:
                feed.refresh_failures = min(feed.refresh_failures + 1, 30)
                delay = min(MAX_BACKOFF_SECONDS, feed.refresh_interval_minutes * 60 * (2 ** min(feed.refresh_failures - 1, 10)))
                feed.next_refresh_at = now + timedelta(seconds=delay)
                feed.last_refresh_error = error[:500]
        session.commit()


def run_one(path: Path, clock=utc_now) -> bool:
    engine = create_sqlite_engine(path)
    try:
        claim = claim_due(engine, clock())
        if claim is None:
            return False
        feed_id, token, version = claim
        error = None
        conflict = False
        try:
            with Session(engine) as session:
                refresh_feed_with_lease(feed_id, session, token, clock=clock)
        except HTTPException as exc:
            conflict = exc.status_code in (404, 409)
            error = str(exc.detail) if isinstance(exc.detail, str) else "Načtení zdroje se nezdařilo."
        except Exception:
            # Do not persist unexpected exception contents, which may include private data.
            error = "Načtení zdroje se nezdařilo kvůli vnitřní chybě."
        finish_claim(engine, feed_id, token, clock(), error, conflict=conflict, expected_version=version)
        return True
    finally:
        engine.dispose()


def _loop(stop: threading.Event):
    while not stop.is_set():
        try:
            path = default_database_path()
            worked = path.is_file() and run_one(path)
        except Exception:
            logger.warning("Plánovač zdrojů se nemohl spustit; další pokus bude odložen.")
            worked = False
        if not worked:
            stop.wait(POLL_SECONDS)


def start_scheduler() -> tuple[threading.Event, threading.Thread]:
    stop = threading.Event()
    thread = threading.Thread(target=_loop, args=(stop,), name="newsrs-feed-scheduler", daemon=True)
    thread.start()
    return stop, thread
