import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs.backup import backup_database
from newsrs.db import create_sqlite_engine
from newsrs.migrate import upgrade_database
from newsrs.models import Article, ArticleDecision, Base, Feed


def test_migration_is_repeatable_and_enforces_provenance(tmp_path):
    path = tmp_path / "newsrs.sqlite3"
    upgrade_database(path)
    upgrade_database(path)
    engine = create_sqlite_engine(path)
    try:
        assert {"feeds", "articles", "article_decisions", "alembic_version"}.issubset(inspect(engine).get_table_names())
        with Session(engine) as session:
            feed = Feed(url="https://example.org/rss", title="Test")
            session.add(feed)
            session.flush()
            article = Article(feed_id=feed.id, identity_key="a" * 64, title="Zpráva")
            article.published_at = datetime(2026, 11, 2, 12, 0, tzinfo=timezone(timedelta(hours=1)))
            session.add(article)
            session.flush()
            session.add(ArticleDecision(article_id=article.id, decision="selected"))
            session.commit()
            session.refresh(article)
            assert article.published_at == datetime(2026, 11, 2, 11, 0, tzinfo=timezone.utc)
            with pytest.raises(IntegrityError):
                session.delete(feed)
                session.commit()
            session.rollback()
            session.add(Article(feed_id=feed.id, identity_key="a" * 64, title="Duplicitní"))
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
        with engine.connect() as connection:
            assert connection.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
            assert connection.execute(text("PRAGMA journal_mode")).scalar_one().lower() == "wal"
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    finally:
        engine.dispose()


def test_backup_contains_committed_wal_data_and_never_overwrites(tmp_path):
    source = tmp_path / "source.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    upgrade_database(source)
    engine = create_sqlite_engine(source)
    try:
        with Session(engine) as session:
            session.add(Feed(url="https://example.org/feed", title="Zdroj"))
            session.commit()
            # Keep the source connection alive while backing up WAL data.
            assert source.with_name(source.name + "-wal").stat().st_size > 0
            backup_database(source, backup)
        with sqlite3.connect(backup) as connection:
            assert connection.execute("SELECT title FROM feeds").fetchall() == [("Zdroj",)]
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            connection.execute("UPDATE feeds SET title = 'Obnovený zdroj'")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT title FROM feeds")).scalar_one() == "Zdroj"
        original = backup.read_bytes()
        with pytest.raises(FileExistsError):
            backup_database(source, backup)
        assert backup.read_bytes() == original
    finally:
        engine.dispose()
