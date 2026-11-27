"""Initial feed and article model; no network fetching is performed here."""
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator
from newsrs.live_alert_history_schema import STATE_EXPRESSION


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class LiveAlertObservation(Base):
    __tablename__ = 'live_alert_observation'
    __table_args__ = (CheckConstraint("key IN ('audio','effect')"), CheckConstraint(STATE_EXPRESSION))
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[str] = mapped_column(Text, nullable=False)


class LiveAlertEvent(Base):
    __tablename__ = 'live_alert_events'
    __table_args__ = (CheckConstraint('id BETWEEN 1 AND 9007199254740991'),
                      CheckConstraint("key IN ('audio','effect')"), CheckConstraint(STATE_EXPRESSION),
                      {'sqlite_autoincrement': True})
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[str] = mapped_column(Text, nullable=False)


class ObsAlertMonitor(Base):
    __tablename__ = 'obs_alert_monitor'
    __table_args__ = (
        CheckConstraint('id=1'),
        CheckConstraint("typeof(enabled)='integer' AND enabled IN (0,1)"),
        CheckConstraint("typeof(revision)='integer' AND revision BETWEEN 1 AND 2147483647"),
        CheckConstraint("state IN ('disabled','starting','active','inactive','inactive_after_active','reconnecting','unavailable')"),
        CheckConstraint("(enabled=0 AND state='disabled') OR (enabled=1 AND state!='disabled')"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    last_attempt_at: Mapped[str | None] = mapped_column(Text)
    last_success_at: Mapped[str | None] = mapped_column(Text)


class ObsAlertEvent(Base):
    __tablename__ = 'obs_alert_events'
    __table_args__ = (
        CheckConstraint('id BETWEEN 1 AND 9007199254740991'),
        CheckConstraint("state IN ('disabled','starting','active','inactive','inactive_after_active','reconnecting','unavailable')"),
        {'sqlite_autoincrement': True},
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[str] = mapped_column(Text, nullable=False)


class AlertObservationState(Base):
    __tablename__ = 'alert_observation_state'
    __table_args__ = (
        CheckConstraint("key IN ('disk','feeds','jobs','gpu_temperature')"),
        CheckConstraint("state IN ('normal','warning','critical','unknown')"),
        CheckConstraint("coverage IN ('available','partial','unknown')"),
    )
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    coverage: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[str] = mapped_column(Text, nullable=False)


class AlertEvent(Base):
    __tablename__ = 'alert_events'
    __table_args__ = (
        CheckConstraint('id BETWEEN 1 AND 9007199254740991'),
        CheckConstraint("key IN ('disk','feeds','jobs','gpu_temperature')"),
        CheckConstraint("state IN ('normal','warning','critical','unknown')"),
        CheckConstraint("coverage IN ('available','partial','unknown')"),
        {'sqlite_autoincrement': True},
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    coverage: Mapped[str] = mapped_column(Text, nullable=False)
    observed_at: Mapped[str] = mapped_column(Text, nullable=False)


class AlertThresholds(Base):
    __tablename__ = 'alert_thresholds'
    __table_args__ = (
        CheckConstraint('id=1'),
        CheckConstraint("typeof(revision)='integer' AND revision BETWEEN 1 AND 2147483647"),
        CheckConstraint("typeof(disk_warning_mib)='integer' AND disk_warning_mib BETWEEN 2 AND 1048576"),
        CheckConstraint("typeof(disk_critical_mib)='integer' AND disk_critical_mib BETWEEN 1 AND 1048575"),
        CheckConstraint("typeof(gpu_warning_c)='integer' AND gpu_warning_c BETWEEN 30 AND 119"),
        CheckConstraint("typeof(gpu_critical_c)='integer' AND gpu_critical_c BETWEEN 31 AND 120"),
        CheckConstraint('disk_critical_mib < disk_warning_mib'),
        CheckConstraint('gpu_warning_c < gpu_critical_c'),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    disk_warning_mib: Mapped[int] = mapped_column(Integer, nullable=False)
    disk_critical_mib: Mapped[int] = mapped_column(Integer, nullable=False)
    gpu_warning_c: Mapped[int] = mapped_column(Integer, nullable=False)
    gpu_critical_c: Mapped[int] = mapped_column(Integer, nullable=False)


class AccessEvent(Base):
    __tablename__ = 'access_events'
    __table_args__ = (
        CheckConstraint('id BETWEEN 1 AND 9007199254740991'),
        CheckConstraint("action IN ('login_accepted','login_rejected','login_limited','login_error','logout')"),
        CheckConstraint("(action IN ('login_accepted','logout') AND session_ref IS NOT NULL) OR "
                        "(action IN ('login_rejected','login_limited','login_error') AND session_ref IS NULL)"),
        CheckConstraint("session_ref IS NULL OR (length(session_ref)=32 AND session_ref NOT GLOB '*[^0-9a-f]*')"),
        {'sqlite_autoincrement': True},
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    session_ref: Mapped[str | None] = mapped_column(Text)


class UTCDateTime(TypeDecorator):
    """Store aware timestamps in a stable UTC representation on SQLite."""
    impl = String(32)
    cache_ok = True

    def process_bind_param(self, value, _dialect):
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Timestamp must include a timezone")
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    def process_result_value(self, value, _dialect):
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value is not None else None


class Feed(Base):
    __tablename__ = "feeds"
    __table_args__ = (
        CheckConstraint("enabled IN (0, 1)", name="ck_feeds_enabled"),
        CheckConstraint("refresh_interval_minutes IS NULL OR refresh_interval_minutes BETWEEN 5 AND 1440", name="ck_feeds_refresh_interval"),
        CheckConstraint("refresh_failures >= 0", name="ck_feeds_refresh_failures"),
        CheckConstraint("last_refresh_conflicts IS NULL OR last_refresh_conflicts >= 0", name="ck_feeds_last_refresh_conflicts"),
        Index("ix_feeds_refresh_due", "enabled", "next_refresh_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    url: Mapped[str] = mapped_column(String(2048), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    etag: Mapped[str | None] = mapped_column(String(1024))
    last_modified: Mapped[str | None] = mapped_column(String(256))
    last_fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    refresh_interval_minutes: Mapped[int | None] = mapped_column(Integer)
    next_refresh_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    refresh_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    last_refresh_error: Mapped[str | None] = mapped_column(String(500))
    last_refresh_conflicts: Mapped[int | None] = mapped_column(Integer)
    last_refresh_batch: Mapped[datetime | None] = mapped_column(UTCDateTime())
    refresh_lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    refresh_lease_token: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now)


class FeedConflictRecord(Base):
    __tablename__ = 'feed_conflict_records'
    __table_args__ = (
        UniqueConstraint('feed_id', 'fingerprint'),
        CheckConstraint('length(snapshot) <= 65536'),
        Index('ix_feed_conflict_records_pending', 'feed_id', 'ignored_at', 'last_seen'),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    feed_id: Mapped[str] = mapped_column(ForeignKey('feeds.id', ondelete='RESTRICT'), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    first_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    ignored_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    active_assignment_id: Mapped[str | None] = mapped_column(String(36))


class FeedConflictAssignment(Base):
    __tablename__ = 'feed_conflict_assignments'
    __table_args__ = (Index('ix_feed_conflict_assignments_guard', 'guard_fingerprint'),
                      CheckConstraint("length(guard_fingerprint)=64 AND guard_fingerprint NOT GLOB '*[^0-9a-f]*'"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conflict_id: Mapped[str] = mapped_column(ForeignKey('feed_conflict_records.id', ondelete='RESTRICT'), nullable=False)
    article_id: Mapped[str] = mapped_column(ForeignKey('articles.id', ondelete='RESTRICT'), nullable=False)
    previous_revision_id: Mapped[str] = mapped_column(ForeignKey('article_revisions.id', ondelete='RESTRICT'), nullable=False)
    result_revision_id: Mapped[str] = mapped_column(ForeignKey('article_revisions.id', ondelete='RESTRICT'), nullable=False)
    guard_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class FeedConflictDecision(Base):
    __tablename__ = 'feed_conflict_decisions'
    __table_args__ = (CheckConstraint("action IN ('skip','reopen')"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conflict_id: Mapped[str] = mapped_column(ForeignKey('feed_conflict_records.id', ondelete='RESTRICT'), nullable=False)
    action: Mapped[str] = mapped_column(String(8), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)


class Article(Base):
    __tablename__ = "articles"
    __table_args__ = (
        UniqueConstraint("feed_id", "identity_key", name="uq_articles_feed_identity"),
        Index("ix_articles_feed_published", "feed_id", "published_at"),
        Index("uq_articles_feed_external_id", "feed_id", "external_id", unique=True),
        Index("uq_articles_feed_url", "feed_id", "url", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    image_url: Mapped[str | None] = mapped_column(String(2048))
    # Restrict deletion so a source cannot silently erase provenance.
    feed_id: Mapped[str] = mapped_column(ForeignKey("feeds.id", ondelete="RESTRICT"), nullable=False)
    identity_key: Mapped[str] = mapped_column(String(64), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(2048))
    url: Mapped[str | None] = mapped_column(String(2048))
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now)


class ArticleRevision(Base):
    __tablename__ = "article_revisions"
    __table_args__ = (
        CheckConstraint("inferred IN (0, 1)", name="ck_article_revisions_inferred"),
        CheckConstraint("sequence > 0", name="ck_article_revisions_sequence"),
        UniqueConstraint("article_id", "sequence", name="uq_article_revisions_sequence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(2048))
    url: Mapped[str | None] = mapped_column(String(2048))
    title: Mapped[str] = mapped_column(String(1000), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    captured_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    # Existing records migrated without past versions cannot establish history.
    inferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ArticleDecision(Base):
    __tablename__ = "article_decisions"
    __table_args__ = (
        CheckConstraint("decision IN ('selected', 'rejected', 'deferred')", name="ck_article_decisions_decision"),
        Index("ix_article_decisions_article_created", "article_id", "created_at"),
        Index("uq_article_decisions_sequence", "article_id", "sequence", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id", ondelete="RESTRICT"), nullable=False)
    # SQLite ADD COLUMN cannot add a non-null column before backfilling; a
    # trigger enforces positive values on all subsequent writes.
    sequence: Mapped[int | None] = mapped_column(Integer)
    revision_id: Mapped[str | None] = mapped_column(ForeignKey("article_revisions.id"))
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class FeedSelectionRule(Base):
    __tablename__ = 'feed_selection_rules'
    feed_id: Mapped[str] = mapped_column(ForeignKey('feeds.id', ondelete='CASCADE'), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    terms_json: Mapped[str] = mapped_column(Text, nullable=False)
    max_age_hours: Mapped[int | None] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class ArticleAutoSelection(Base):
    __tablename__ = 'article_auto_selections'
    decision_id: Mapped[str] = mapped_column(ForeignKey('article_decisions.id', ondelete='RESTRICT'), primary_key=True)
    rule_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    terms_json: Mapped[str] = mapped_column(Text, nullable=False)
    max_age_hours: Mapped[int | None] = mapped_column(Integer)
    matched_term: Mapped[str | None] = mapped_column(String(80))


class ArticleAgentDecision(Base):
    __tablename__ = 'article_agent_decisions'
    decision_id: Mapped[str] = mapped_column(ForeignKey('article_decisions.id', ondelete='RESTRICT'), primary_key=True)


class PromptTemplate(Base):
    __tablename__ = "prompt_templates"
    __table_args__ = (CheckConstraint("enabled IN (0, 1)", name="ck_prompt_templates_enabled"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now, onupdate=utc_now)


class PromptRevision(Base):
    __tablename__ = "prompt_revisions"
    __table_args__ = (
        CheckConstraint("sequence > 0", name="ck_prompt_revisions_sequence"),
        UniqueConstraint("template_id", "sequence", name="uq_prompt_revisions_sequence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    template_id: Mapped[str] = mapped_column(ForeignKey("prompt_templates.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    instruction: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(String(16), CheckConstraint("origin IN ('local', 'imported')", name="ck_prompt_revisions_origin"), nullable=False, default="local", server_default="local")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class MusicStyle(Base):
    __tablename__ = 'music_styles'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class MusicStyleRevision(Base):
    __tablename__ = 'music_style_revisions'
    __table_args__ = (UniqueConstraint('style_id', 'sequence'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    style_id: Mapped[str] = mapped_column(ForeignKey('music_styles.id', ondelete='RESTRICT'), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(String(1000), nullable=False)
    instruction: Mapped[str] = mapped_column(String(500), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class CreationSet(Base):
    __tablename__ = 'creation_sets'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class CreationSetRevision(Base):
    __tablename__ = 'creation_set_revisions'
    __table_args__ = (UniqueConstraint('set_id', 'sequence'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    set_id: Mapped[str] = mapped_column(ForeignKey('creation_sets.id', ondelete='RESTRICT'), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(String(1000), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    prompt_revision_id: Mapped[str] = mapped_column(ForeignKey('prompt_revisions.id', ondelete='RESTRICT'), nullable=False)
    style_revision_id: Mapped[str] = mapped_column(ForeignKey('music_style_revisions.id', ondelete='RESTRICT'), nullable=False)
    lyric_style: Mapped[str] = mapped_column(String(500), nullable=False)
    output_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    model: Mapped[str] = mapped_column(String(32), nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    steps: Mapped[int] = mapped_column(Integer, nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    prevent_early_end: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class LyricDocument(Base):
    __tablename__ = "lyric_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    article_revision_id: Mapped[str] = mapped_column(ForeignKey("article_revisions.id", ondelete="RESTRICT"), nullable=False)
    selection_decision_id: Mapped[str] = mapped_column(ForeignKey("article_decisions.id", ondelete="RESTRICT"), nullable=False)
    origin: Mapped[str] = mapped_column(String(16), CheckConstraint("origin IN ('manual', 'local_ai')", name="ck_lyric_documents_origin"), nullable=False, default="manual", server_default="manual")
    # Keep the source label at the time of creation, even if the feed is renamed.
    source_title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class LyricDocumentSource(Base):
    __tablename__ = "lyric_document_sources"
    __table_args__ = (CheckConstraint("position BETWEEN 1 AND 9"),
                      UniqueConstraint("document_id", "position"),
                      UniqueConstraint("document_id", "article_revision_id"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("lyric_documents.id", ondelete="RESTRICT"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    article_revision_id: Mapped[str] = mapped_column(ForeignKey("article_revisions.id", ondelete="RESTRICT"), nullable=False)
    selection_decision_id: Mapped[str] = mapped_column(ForeignKey("article_decisions.id", ondelete="RESTRICT"), nullable=False)
    source_title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)


class LyricRevision(Base):
    __tablename__ = "lyric_revisions"
    __table_args__ = (
        CheckConstraint("sequence > 0", name="ck_lyric_revisions_sequence"),
        CheckConstraint("status IN ('draft', 'approved')", name="ck_lyric_revisions_status"),
        UniqueConstraint("document_id", "sequence", name="uq_lyric_revisions_sequence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("lyric_documents.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class LyricAgentRevision(Base):
    __tablename__ = 'lyric_agent_revisions'
    __table_args__ = (
        CheckConstraint("operation IN ('create', 'edit')"),
        CheckConstraint("(operation='create' AND request_key IS NOT NULL AND request_sha256 IS NOT NULL) OR "
                        "(operation='edit' AND request_key IS NULL AND request_sha256 IS NULL)"),
        UniqueConstraint('request_key', name='uq_lyric_agent_revisions_request_key'),
    )
    revision_id: Mapped[str] = mapped_column(ForeignKey('lyric_revisions.id', ondelete='RESTRICT'), primary_key=True)
    operation: Mapped[str] = mapped_column(String(6), nullable=False)
    request_key: Mapped[str | None] = mapped_column(String(36), nullable=True)
    request_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)


class GenerationJob(Base):
    __tablename__ = "generation_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'cancel_requested', 'interrupted', 'failed', 'cancelled', 'succeeded')", name="ck_jobs_status"),
        CheckConstraint("attempt >= 0 AND max_attempts BETWEEN 1 AND 10 AND attempt <= max_attempts", name="ck_jobs_attempts"),
        CheckConstraint("duration_seconds BETWEEN 1 AND 600", name="ck_jobs_duration"),
        CheckConstraint("progress IS NULL OR (progress >= 0 AND progress <= 1)", name="ck_jobs_progress"),
        CheckConstraint("(status IN ('running', 'cancel_requested') AND lease_token IS NOT NULL AND lease_until IS NOT NULL) OR (status NOT IN ('running', 'cancel_requested') AND lease_token IS NULL AND lease_until IS NULL)", name="ck_jobs_lease"),
        CheckConstraint("(status = 'succeeded' AND result_id IS NOT NULL) OR (status != 'succeeded' AND result_id IS NULL)", name="ck_jobs_result"),
        CheckConstraint("retry_of_job_id IS NULL OR retry_of_job_id != id", name="ck_jobs_retry_not_self"),
        Index("ix_jobs_status_created", "status", "created_at", "id"),
        Index("uq_generation_jobs_retry_of", "retry_of_job_id", unique=True),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    lyric_revision_id: Mapped[str] = mapped_column(ForeignKey("lyric_revisions.id", ondelete="RESTRICT"), nullable=False)
    retry_of_job_id: Mapped[str | None] = mapped_column(ForeignKey("generation_jobs.id"))
    engine: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    style: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    style_revision_id: Mapped[str | None] = mapped_column(ForeignKey('music_style_revisions.id', ondelete='RESTRICT'), nullable=True)
    creation_set_revision_id: Mapped[str | None] = mapped_column(ForeignKey('creation_set_revisions.id', ondelete='RESTRICT'), nullable=True)
    steps: Mapped[int] = mapped_column(Integer, nullable=False, default=8, server_default="8")
    prevent_early_end: Mapped[bool] = mapped_column(Boolean, CheckConstraint('prevent_early_end IN (0,1)'), nullable=False, default=False, server_default=text('0'))
    audio_format: Mapped[str] = mapped_column(String(4), CheckConstraint("audio_format IN ('wav', 'flac')"), nullable=False, default='wav', server_default='wav')
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime())
    progress: Mapped[float | None] = mapped_column(Float())
    result_id: Mapped[str | None] = mapped_column(String(36), unique=True)
    failure_code: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class GenerationJobEvent(Base):
    __tablename__ = "generation_job_events"
    __table_args__ = (
        CheckConstraint("sequence > 0 AND attempt >= 0", name="ck_job_events_sequence"),
        UniqueConstraint("job_id", "sequence", name="uq_job_events_sequence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("generation_jobs.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class GenerationJobAgentEvent(Base):
    __tablename__ = 'generation_job_agent_events'
    event_id: Mapped[str] = mapped_column(ForeignKey('generation_job_events.id', ondelete='RESTRICT'), primary_key=True)


class PluginGeneration(Base):
    __tablename__ = 'plugin_generations'
    __table_args__ = (
        CheckConstraint("length(plugin_id) BETWEEN 2 AND 63 AND substr(plugin_id, 1, 1) GLOB '[a-z]' AND plugin_id NOT GLOB '*[^a-z0-9-]*'"),
        CheckConstraint('length(plugin_version) BETWEEN 5 AND 64'),
        CheckConstraint("length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^a-f0-9]*'"),
        CheckConstraint("length(entrypoint_sha256) = 64 AND entrypoint_sha256 NOT GLOB '*[^a-f0-9]*'"),
    )
    generation_id: Mapped[str] = mapped_column(ForeignKey('lyric_generations.id', ondelete='RESTRICT'), primary_key=True)
    plugin_id: Mapped[str] = mapped_column(String(63), nullable=False)
    plugin_version: Mapped[str] = mapped_column(String(128), nullable=False)
    manifest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    entrypoint_sha256: Mapped[str] = mapped_column(String(64), nullable=False)


class LyricGenerationSource(Base):
    __tablename__ = "lyric_generation_sources"
    __table_args__ = (CheckConstraint("position BETWEEN 1 AND 9"),
                      UniqueConstraint("generation_id", "position"),
                      UniqueConstraint("generation_id", "article_revision_id"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    generation_id: Mapped[str] = mapped_column(ForeignKey("lyric_generations.id", ondelete="RESTRICT"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    article_revision_id: Mapped[str] = mapped_column(ForeignKey("article_revisions.id", ondelete="RESTRICT"), nullable=False)
    selection_decision_id: Mapped[str] = mapped_column(ForeignKey("article_decisions.id", ondelete="RESTRICT"), nullable=False)
    source_title: Mapped[str] = mapped_column(String(300), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)


class LyricGeneration(Base):
    __tablename__ = "lyric_generations"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'completed', 'failed', 'interrupted')", name="ck_lyric_generations_status"),
        CheckConstraint("(status = 'completed' AND document_id IS NOT NULL) OR (status != 'completed' AND document_id IS NULL)", name="ck_lyric_generations_document"),
        CheckConstraint("output_limit BETWEEN 1 AND 8192 AND timeout_seconds BETWEEN 1 AND 120", name="ck_lyric_generations_limits"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    request_key: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    article_revision_id: Mapped[str] = mapped_column(ForeignKey("article_revisions.id", ondelete="RESTRICT"), nullable=False)
    selection_decision_id: Mapped[str] = mapped_column(ForeignKey("article_decisions.id", ondelete="RESTRICT"), nullable=False)
    prompt_revision_id: Mapped[str] = mapped_column(ForeignKey("prompt_revisions.id", ondelete="RESTRICT"), nullable=False)
    creation_set_revision_id: Mapped[str | None] = mapped_column(ForeignKey('creation_set_revisions.id', ondelete='RESTRICT'), nullable=True)
    prompt_name: Mapped[str] = mapped_column(String(160), nullable=False)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("lyric_documents.id", ondelete="RESTRICT"), unique=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    provider: Mapped[str] = mapped_column(String(16), CheckConstraint("provider IN ('local', 'openai', 'anthropic')", name="ck_lyric_generations_provider"), nullable=False, default="local", server_default="local")
    model_requested: Mapped[str] = mapped_column(String(200), nullable=False)
    model_returned: Mapped[str | None] = mapped_column(String(200))
    endpoint: Mapped[str] = mapped_column(String(128), nullable=False)
    system_instruction: Mapped[str] = mapped_column(Text, nullable=False)
    source_message: Mapped[str] = mapped_column(Text, nullable=False)
    output_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    failure_code: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class MusicArtifact(Base):
    __tablename__ = "music_artifacts"
    __table_args__ = (CheckConstraint("size_bytes > 0 AND frames > 0 AND sample_rate = 48000 AND channels = 2 AND sample_width = 2", name="ck_music_artifacts_format"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("generation_jobs.id", ondelete="RESTRICT"), nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    frames: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_rate: Mapped[int] = mapped_column(Integer, nullable=False)
    channels: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_width: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    audio_purge: Mapped[str | None] = mapped_column(String(7))
    audio_format: Mapped[str] = mapped_column(String(4), CheckConstraint("audio_format IN ('wav', 'flac')"), nullable=False, default='wav', server_default='wav')


class Vst3ParameterSetting(Base):
    __tablename__ = 'vst3_parameter_settings'
    __table_args__ = (UniqueConstraint('snapshot_signature', 'class_id', 'name_key'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    name_key: Mapped[str] = mapped_column(String(360), nullable=False)
    snapshot_signature: Mapped[str] = mapped_column(String(64), nullable=False)
    class_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parameters_json: Mapped[str] = mapped_column(Text, nullable=False)
    tail_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class Vst3Derivation(Base):
    __tablename__ = 'vst3_derivations'
    artifact_id: Mapped[str] = mapped_column(ForeignKey('music_artifacts.id', ondelete='RESTRICT'), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    source_artifact_id: Mapped[str] = mapped_column(ForeignKey('music_artifacts.id', ondelete='RESTRICT'), nullable=False)
    source_decision_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_signature: Mapped[str] = mapped_column(String(64), nullable=False)
    class_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parameters_json: Mapped[str] = mapped_column(Text, nullable=False, default='[]', server_default='[]')
    tail_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    clipped_samples: Mapped[int] = mapped_column(Integer, nullable=False)
    latency_samples: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class Vst3Publication(Base):
    __tablename__ = 'vst3_publications'
    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    source_artifact_id: Mapped[str] = mapped_column(ForeignKey('music_artifacts.id', ondelete='RESTRICT'), nullable=False)
    source_decision_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_signature: Mapped[str] = mapped_column(String(64), nullable=False)
    class_id: Mapped[str] = mapped_column(String(32), nullable=False)
    parameters_json: Mapped[str] = mapped_column(Text, nullable=False, default='[]', server_default='[]')
    tail_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    clipped_samples: Mapped[int] = mapped_column(Integer, nullable=False)
    latency_samples: Mapped[int] = mapped_column(Integer, nullable=False)
    output_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    frames: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class TrackDecision(Base):
    __tablename__ = "track_decisions"
    __table_args__ = (
        CheckConstraint("sequence > 0", name="ck_track_decisions_sequence"),
        CheckConstraint("decision IN ('approved', 'rejected', 'draft')", name="ck_track_decisions_decision"),
        UniqueConstraint("artifact_id", "sequence", name="uq_track_decisions_sequence"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("music_artifacts.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class TrackAgentDecision(Base):
    __tablename__ = 'track_agent_decisions'
    decision_id: Mapped[str] = mapped_column(ForeignKey('track_decisions.id', ondelete='RESTRICT'), primary_key=True)


class PlaylistState(Base):
    __tablename__ = "playlist_state"
    __table_args__ = (CheckConstraint("id = 'main' AND revision >= 0", name="ck_playlist_state"),)
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)


class PlaylistRules(Base):
    __tablename__ = 'playlist_rules'
    __table_args__ = (CheckConstraint("id = 'main' AND repeat IN (0, 1) AND skip_invalid IN (0, 1) AND revision > 0"),
                      CheckConstraint('auto_add_approved IN (0, 1)'))
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    repeat: Mapped[bool] = mapped_column(Boolean, nullable=False)
    skip_invalid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    auto_add_approved: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text('0'))
    revision: Mapped[int] = mapped_column(Integer, nullable=False)


class PlaylistPlaybackEvent(Base):
    """A browser report, not proof of audible playback or streaming."""
    __tablename__ = 'playlist_playback_events'
    __table_args__ = (CheckConstraint('length(id) = 36'), CheckConstraint('length(entry_id) = 36'),
                      Index('ix_playlist_playback_events_created', 'created_at', 'id'))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    entry_id: Mapped[str] = mapped_column(String(36), nullable=False)
    artifact_id: Mapped[str] = mapped_column(ForeignKey('music_artifacts.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class PlaylistPlaybackLease(Base):
    __tablename__ = 'playlist_playback_lease'
    __table_args__ = (CheckConstraint('id = 1'), CheckConstraint('length(token_hash) = 64'),
                      CheckConstraint('expires_unix > 0'),
                      CheckConstraint('reported_entry_id IS NULL OR length(reported_entry_id) = 36'),
                      CheckConstraint('reported_at IS NULL OR reported_at > 0'))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_unix: Mapped[float] = mapped_column(Float, nullable=False)
    reported_entry_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reported_at: Mapped[float | None] = mapped_column(Float, nullable=True)


class PlaylistEntry(Base):
    __tablename__ = "playlist_entries"
    __table_args__ = (CheckConstraint("position >= 0", name="ck_playlist_entry_position"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    artifact_id: Mapped[str] = mapped_column(ForeignKey("music_artifacts.id", ondelete="RESTRICT"), nullable=False, unique=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class PlaylistEvent(Base):
    __tablename__ = "playlist_events"
    __table_args__ = (CheckConstraint("revision > 0 AND action IN ('added', 'removed', 'reordered')", name="ck_playlist_event"),
                      CheckConstraint("origin IN ('manual', 'approval') AND (origin != 'approval' OR action = 'added')"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    artifact_id: Mapped[str | None] = mapped_column(ForeignKey("music_artifacts.id", ondelete="RESTRICT"))
    order_json: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'manual'"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class PlaylistAgentEvent(Base):
    __tablename__ = 'playlist_agent_events'
    event_id: Mapped[str] = mapped_column(ForeignKey('playlist_events.id', ondelete='RESTRICT'), primary_key=True)


class MusicModelPreference(Base):
    __tablename__ = 'music_model_preferences'
    __table_args__ = (CheckConstraint("id = 'main' AND source IN ('local_studio', 'managed') AND revision >= 0", name='ck_music_model_preferences'),)
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)


class ModelLicenseAcknowledgment(Base):
    __tablename__ = 'model_license_acknowledgments'
    __table_args__ = (UniqueConstraint('repository', 'revision', 'license_id', name='uq_model_license_ack'),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    repository: Mapped[str] = mapped_column(String(120), nullable=False)
    revision: Mapped[str] = mapped_column(String(40), nullable=False)
    license_id: Mapped[str] = mapped_column(String(32), nullable=False)
    license_url: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, default=utc_now)


class StreamProfile(Base):
    __tablename__ = 'stream_profiles'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    current_revision: Mapped[int] = mapped_column(Integer, CheckConstraint('current_revision > 0'), nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False)


class StreamProfileRevision(Base):
    __tablename__ = 'stream_profile_revisions'
    profile_id: Mapped[str] = mapped_column(String(36), ForeignKey('stream_profiles.id', ondelete='RESTRICT'), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, CheckConstraint('sequence > 0'), primary_key=True)
    config_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)


class VisualAsset(Base):
    __tablename__ = 'visual_assets'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    media_type: Mapped[str] = mapped_column(String(20), CheckConstraint("media_type IN ('image/png','image/jpeg','image/webp','video/mp4','video/webm')"), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, CheckConstraint('size_bytes > 0 AND size_bytes <= 1073741824'), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)


class VisualScene(Base):
    __tablename__ = 'visual_scenes'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    current_revision: Mapped[int] = mapped_column(Integer, CheckConstraint('current_revision > 0'), nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False)


class VisualSceneRevision(Base):
    __tablename__ = 'visual_scene_revisions'
    scene_id: Mapped[str] = mapped_column(String(36), ForeignKey('visual_scenes.id', ondelete='RESTRICT'), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, CheckConstraint('sequence > 0'), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)
    transition: Mapped[str] = mapped_column(String(8), CheckConstraint("transition IN ('cut', 'fade')"), nullable=False, server_default=text("'cut'"))


class VisualSceneAgentRevision(Base):
    __tablename__ = 'visual_scene_agent_revisions'
    __table_args__ = (ForeignKeyConstraint(['scene_id', 'sequence'], ['visual_scene_revisions.scene_id', 'visual_scene_revisions.sequence'], ondelete='RESTRICT'),)
    scene_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True)


class VisualSceneItem(Base):
    __tablename__ = 'visual_scene_items'
    __table_args__ = (ForeignKeyConstraint(['scene_id', 'sequence'], ['visual_scene_revisions.scene_id', 'visual_scene_revisions.sequence'], ondelete='RESTRICT'),)
    scene_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, CheckConstraint('position >= 0'), primary_key=True)
    asset_id: Mapped[str] = mapped_column(String(36), ForeignKey('visual_assets.id', ondelete='RESTRICT'), nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, CheckConstraint('duration_seconds BETWEEN 2 AND 600'), nullable=False)
    fit: Mapped[str] = mapped_column(String(8), CheckConstraint("fit IN ('contain', 'cover')"), nullable=False)
    caption: Mapped[str] = mapped_column(String(300), nullable=False)


class VisualSceneOverlay(Base):
    __tablename__ = 'visual_scene_overlays'
    __table_args__ = (ForeignKeyConstraint(['scene_id', 'sequence'], ['visual_scene_revisions.scene_id', 'visual_scene_revisions.sequence'], ondelete='RESTRICT'),)
    scene_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, CheckConstraint('position BETWEEN 0 AND 9'), primary_key=True)
    asset_id: Mapped[str] = mapped_column(String(36), ForeignKey('visual_assets.id', ondelete='RESTRICT'), nullable=False)
    x_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('x_percent BETWEEN 0 AND 100'), nullable=False)
    y_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('y_percent BETWEEN 0 AND 100'), nullable=False)
    width_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('width_percent BETWEEN 1 AND 100'), nullable=False)
    opacity_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('opacity_percent BETWEEN 1 AND 100'), nullable=False)


class VisualSceneTextLayer(Base):
    __tablename__ = 'visual_scene_text_layers'
    __table_args__ = (ForeignKeyConstraint(['scene_id', 'sequence'], ['visual_scene_revisions.scene_id', 'visual_scene_revisions.sequence'], ondelete='RESTRICT'),)
    scene_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, CheckConstraint('position BETWEEN 0 AND 9'), primary_key=True)
    content: Mapped[str] = mapped_column(String(300), CheckConstraint('length(content) BETWEEN 1 AND 300'), nullable=False)
    x_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('x_percent BETWEEN 0 AND 100'), nullable=False)
    y_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('y_percent BETWEEN 0 AND 100'), nullable=False)
    width_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('width_percent BETWEEN 1 AND 100'), nullable=False)
    size_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('size_percent BETWEEN 1 AND 12'), nullable=False)
    opacity_percent: Mapped[int] = mapped_column(Integer, CheckConstraint('opacity_percent BETWEEN 1 AND 100'), nullable=False)
    color: Mapped[str] = mapped_column(String(7), CheckConstraint("color GLOB '#[0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F][0-9A-F]'"), nullable=False)
    background: Mapped[str] = mapped_column(String(8), CheckConstraint("background IN ('none', 'dark')"), nullable=False)
    alignment: Mapped[str] = mapped_column(String(8), CheckConstraint("alignment IN ('left', 'center', 'right')"), nullable=False)
