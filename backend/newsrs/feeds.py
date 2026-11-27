"""Local feed configuration and validation."""
from collections.abc import Generator
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text, or_, exists, literal_column
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.models import Article, Feed, FeedConflictRecord, utc_now

router = APIRouter(prefix="/api/v1/feeds", tags=["feeds"])


def validate_feed_url(value: str) -> str:
    value = value.strip()
    if len(value) > 2048 or any(ord(ch) < 33 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF or ord(ch) in (0xFFFE, 0xFFFF) for ch in value):
        raise ValueError("Adresa zdroje obsahuje nepovolené znaky")
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Zadejte úplnou adresu HTTP nebo HTTPS")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("Adresa nesmí obsahovat přihlašovací údaje")
        secret_names = {"token", "access_token", "api_key", "apikey", "key", "password", "secret", "authorization"}
        if any(name.casefold() in secret_names for name, _ in parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=100)):
            raise ValueError("Adresa nesmí obsahovat přihlašovací údaje v parametrech")
        # Accessing port detects malformed and out-of-range ports.
        port = parsed.port
        hostname = parsed.hostname.encode("idna").decode("ascii").lower()
        if ":" in hostname:
            hostname = f"[{hostname}]"
        netloc = hostname + (f":{port}" if port is not None else "")
        return urlunsplit((parsed.scheme.lower(), netloc, parsed.path or "/", parsed.query, ""))
    except (UnicodeError, ValueError) as exc:
        raise ValueError(str(exc)) from exc


def validate_feed_title(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Zadejte název zdroje")
    if any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF or ord(ch) in (0xFFFE, 0xFFFF) for ch in value):
        raise ValueError("Název zdroje obsahuje nepovolené znaky")
    return value


class FeedCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=300)
    url: str = Field(min_length=1, max_length=2048)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        return validate_feed_title(value)

    @field_validator("url")
    @classmethod
    def clean_url(cls, value: str) -> str:
        return validate_feed_url(value)


class FeedUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=300)
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    enabled: bool | None = None
    refresh_interval_minutes: int | None = Field(default=None, ge=5, le=1440)
    expected_version: int | None = Field(default=None, ge=0, le=2147483647)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str | None) -> str | None:
        if value is not None:
            value = validate_feed_title(value)
        return value

    @field_validator("url")
    @classmethod
    def clean_url(cls, value: str | None) -> str | None:
        return validate_feed_url(value) if value is not None else None


class FeedView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    url: str
    enabled: bool
    last_fetched_at: datetime | None
    refresh_interval_minutes: int | None
    next_refresh_at: datetime | None
    last_refresh_error: str | None
    last_refresh_conflicts: int | None


class FeedListView(FeedView):
    attention_required: bool
    configuration_version: int


def session_for_request() -> Generator[Session, None, None]:
    path: Path = default_database_path()
    if not path.is_file():
        raise HTTPException(status_code=503, detail="Databáze není připravena. Spusťte migrace.")
    engine = create_sqlite_engine(path)
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def get_feed(session: Session, feed_id: str) -> Feed:
    feed = session.get(Feed, feed_id)
    if feed is None:
        raise HTTPException(status_code=404, detail="Zdroj nebyl nalezen")
    return feed


def needs_attention():
    return Feed.enabled.is_(True) & or_(Feed.last_refresh_error.is_not(None), Feed.last_refresh_conflicts > 0,
        exists().where(FeedConflictRecord.feed_id == Feed.id, FeedConflictRecord.ignored_at.is_(None)))


@router.get("", response_model=list[FeedView])
def list_feeds(attention_only: bool = False, session: Session = Depends(session_for_request)):
    query = select(Feed).order_by(Feed.title, Feed.id)
    if attention_only:
        query = query.where(needs_attention())
    return list(session.scalars(query))


@router.get('/attention-list', response_model=list[FeedListView])
def list_feed_attention(session: Session = Depends(session_for_request)):
    """Read sources and their attention status from a single database snapshot."""
    version = literal_column('(SELECT COALESCE((SELECT version FROM feed_configuration_versions WHERE feed_id = feeds.id), 0))')
    query = select(Feed, needs_attention().label('attention_required'), version).order_by(Feed.title, Feed.id)
    return [FeedListView(**FeedView.model_validate(feed).model_dump(), attention_required=bool(attention), configuration_version=version)
            for feed, attention, version in session.execute(query)]


@router.post("", response_model=FeedView, status_code=status.HTTP_201_CREATED)
def add_feed(data: FeedCreate, session: Session = Depends(session_for_request)):
    feed = Feed(title=data.title, url=data.url, enabled=True, refresh_interval_minutes=10,
                next_refresh_at=utc_now() + timedelta(minutes=10))
    session.add(feed)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="Zdroj s touto adresou již existuje") from exc
    session.refresh(feed)
    return feed


@router.patch("/{feed_id}", response_model=FeedView)
def update_feed(feed_id: str, data: FeedUpdate, session: Session = Depends(session_for_request)):
    session.execute(text("BEGIN IMMEDIATE"))
    feed = update_feed_locked(feed_id, data, session)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="Zdroj s touto adresou již existuje") from exc
    session.refresh(feed)
    return feed


def update_feed_locked(feed_id: str, data: FeedUpdate, session: Session):
    """Apply common update validation inside a transaction already held by the caller."""
    feed = get_feed(session, feed_id)
    if data.expected_version is not None:
        version = session.execute(text('SELECT version FROM feed_configuration_versions WHERE feed_id=:id'), {'id': feed_id}).scalar_one_or_none() or 0
        if version != data.expected_version:
            raise HTTPException(status_code=409, detail='Zdroj se mezitím změnil; obnovte seznam a zkontrolujte úpravu.')
    url_changed = data.url is not None and data.url != feed.url
    if url_changed:
        if session.scalar(select(Article.id).where(Article.feed_id == feed_id).limit(1)) is not None:
            raise HTTPException(status_code=409, detail="Zdroj už obsahuje zprávy. Pro jinou adresu přidejte nový zdroj.")
        feed.url = data.url
        feed.etag = feed.last_modified = None
        feed.last_fetched_at = None
        feed.last_refresh_conflicts = None
        feed.last_refresh_batch = None
    if data.title is not None:
        feed.title = data.title
    if data.enabled is not None:
        feed.enabled = data.enabled
    if "refresh_interval_minutes" in data.model_fields_set:
        feed.refresh_interval_minutes = data.refresh_interval_minutes
    if url_changed or "refresh_interval_minutes" in data.model_fields_set or data.enabled is not None:
        feed.refresh_lease_until = feed.refresh_lease_token = None
        feed.refresh_failures = 0
        feed.last_refresh_error = None
        feed.next_refresh_at = (utc_now() + timedelta(minutes=feed.refresh_interval_minutes)
                                if feed.enabled and feed.refresh_interval_minutes else None)
    return feed


@router.delete("/{feed_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_feed(feed_id: str, expected_version: int | None = None, session: Session = Depends(session_for_request)):
    session.execute(text('BEGIN IMMEDIATE'))
    feed = get_feed(session, feed_id)
    if expected_version is not None:
        version = session.execute(text('SELECT version FROM feed_configuration_versions WHERE feed_id=:id'), {'id': feed_id}).scalar_one_or_none() or 0
        if version != expected_version:
            raise HTTPException(status_code=409, detail='Zdroj se mezitím změnil; obnovte seznam a zkontrolujte odstranění.')
    session.delete(feed)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="Zdroj obsahuje zprávy a nelze jej smazat") from exc
