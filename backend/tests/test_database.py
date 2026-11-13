import sqlite3
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from newsrs.backup import backup_database
from newsrs.db import create_sqlite_engine
from newsrs.migrate import upgrade_database
from newsrs.models import Article, ArticleDecision, Base, Feed


def assert_schema_matches_metadata(connection):
    """Check ORM tables and explicitly declared SQL-managed tables and FKs."""
    from newsrs import backup_bundle
    declared = set()
    for name, statements in vars(backup_bundle).items():
        if name.endswith('_SCHEMA') and isinstance(statements, tuple):
            for statement in statements:
                if isinstance(statement, str):
                    match = re.match(r'\s*CREATE TABLE\s+(?:IF NOT EXISTS\s+)?([a-z0-9_]+)', statement, re.I)
                    if match: declared.add(match.group(1))
    orm_tables = set(Base.metadata.tables)
    actual = set(inspect(connection).get_table_names()) - {'alembic_version'}
    assert actual == orm_tables | declared
    sql_managed = declared - orm_tables
    def include_object(obj, name, type_, reflected, compare_to):
        return not (type_ == 'table' and reflected and name in sql_managed)
    differences = compare_metadata(MigrationContext.configure(connection, opts={'include_object':include_object}), Base.metadata)
    # SQLAlchemy's SQLite reflection omits ON DELETE for inline REFERENCES.
    # Verify those exact constraints using SQLite's authoritative PRAGMA instead
    # of masking unrelated changes in the ORM metadata comparison.
    inline = {
        ('music_style_revisions','style_id','music_styles'),
        ('creation_set_revisions','set_id','creation_sets'),
        ('creation_set_revisions','prompt_revision_id','prompt_revisions'),
        ('creation_set_revisions','style_revision_id','music_style_revisions'),
        ('generation_jobs','style_revision_id','music_style_revisions'),
        ('generation_jobs','creation_set_revision_id','creation_set_revisions'),
        ('lyric_generations','creation_set_revision_id','creation_set_revisions'),
        ('agent_model_license_requests','acknowledgment_id','model_license_acknowledgments'),
    }
    for table, column, target in inline:
        keys = connection.exec_driver_sql(f'PRAGMA foreign_key_list("{table}")').mappings().all()
        assert any(row['from'] == column and row['table'] == target and row['to'] == 'id' and row['on_delete'] == 'RESTRICT' and row['on_update'] == 'NO ACTION' for row in keys)
    sqlite_booleans = {('creation_set_revisions','enabled'), ('creation_set_revisions','prevent_early_end'), ('music_style_revisions','enabled')}
    for table, column in sqlite_booleans:
        ddl = connection.execute(text('SELECT sql FROM sqlite_master WHERE type=:kind AND name=:name'), {'kind':'table','name':table}).scalar_one()
        assert f'check({column}in(0,1))' in re.sub(r'\s+', '', ddl).lower()
    def reflected_inline(diff):
        if not isinstance(diff, tuple) or diff[0] not in ('add_fk','remove_fk'): return False
        constraint = diff[1]
        if len(constraint.elements) != 1: return False
        element = constraint.elements[0]
        return ((constraint.table.name, element.parent.name, element.column.table.name) in inline
                and element.column.name == 'id' and constraint.ondelete in (None,'RESTRICT')
                and constraint.onupdate in (None,'NO ACTION') and constraint.deferrable is None and constraint.initially is None)
    def sqlite_boolean(diff):
        return (isinstance(diff, list) and len(diff) == 1 and diff[0][0] == 'modify_type'
                and (diff[0][2],diff[0][3]) in sqlite_booleans
                and str(diff[0][5]).upper() == 'INTEGER' and str(diff[0][6]).upper() == 'BOOLEAN')
    assert [diff for diff in differences if not reflected_inline(diff) and not sqlite_boolean(diff)] == []


def test_migration_command_respects_desktop_lock_and_never_creates_database_while_busy(tmp_path):
    from newsrs.app_lock import desktop_lock
    path = tmp_path / 'newsrs.sqlite3'
    env = {**os.environ, 'NEWSRS_DATA_DIR': str(tmp_path), 'PYTHONUTF8': '1'}
    with desktop_lock(path):
        result = subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=env,
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == 2
        assert 'už s touto databází běží' in result.stderr
        assert not path.exists()
    result = subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert path.is_file()


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux music lock protocol')
@pytest.mark.parametrize('lock_name', ['.music-watch.lock', '.music-worker.lock'])
def test_migration_command_rejects_running_music_without_changing_database(tmp_path, lock_name):
    import fcntl
    import hashlib
    path = tmp_path / 'newsrs.sqlite3'
    upgrade_database(path)
    before = hashlib.sha256(path.read_bytes()).digest()
    env = {**os.environ, 'NEWSRS_DATA_DIR': str(tmp_path), 'PYTHONUTF8': '1'}
    fd = os.open(tmp_path / lock_name, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=env,
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == 2
        assert 'ukončete hudební proces' in result.stderr
        assert hashlib.sha256(path.read_bytes()).digest() == before
    finally:
        os.close(fd)
    result = subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux music lock protocol')
def test_migration_command_rejects_symlink_music_lock_without_touching_target(tmp_path):
    target = tmp_path / 'unrelated'
    target.write_text('unchanged')
    (tmp_path / '.music-watch.lock').symlink_to(target)
    env = {**os.environ, 'NEWSRS_DATA_DIR': str(tmp_path), 'PYTHONUTF8': '1'}
    result = subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=env,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 2
    assert target.read_text() == 'unchanged'
    assert not (tmp_path / 'newsrs.sqlite3').exists()


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux music watcher')
def test_migration_command_rejects_real_watcher_until_stopped(tmp_path):
    import select
    path = tmp_path / 'newsrs.sqlite3'
    upgrade_database(path)
    env = {**os.environ, 'NEWSRS_DATA_DIR': str(tmp_path), 'PYTHONUTF8': '1'}
    read_fd, write_fd = os.pipe()
    try:
        watcher = subprocess.Popen(
            [sys.executable, '-m', 'newsrs.music_watch', '--run', '--poll-seconds', '1',
             '--ready-fd', str(write_fd)], env=env, pass_fds=(write_fd,),
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except BaseException:
        os.close(read_fd)
        os.close(write_fd)
        raise
    os.close(write_fd)
    try:
        ready, _, _ = select.select([read_fd], [], [], 15)
        assert ready and os.read(read_fd, 1) == b'1', 'watcher did not become ready'
        result = subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=env,
                                capture_output=True, text=True, timeout=15)
        assert result.returncode == 2
        assert 'ukončete hudební proces' in result.stderr
    finally:
        os.close(read_fd)
        if watcher.poll() is None:
            watcher.terminate()
        try:
            watcher.wait(timeout=10)
        except subprocess.TimeoutExpired:
            watcher.kill()
            watcher.wait(timeout=10)
        watcher.stderr.close()
    assert watcher.returncode == 0
    result = subprocess.run([sys.executable, '-m', 'newsrs.migrate'], env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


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
            session.add(ArticleDecision(article_id=article.id, sequence=1, decision="selected"))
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
            assert_schema_matches_metadata(connection)
    finally:
        engine.dispose()


def test_schema_guard_rejects_undeclared_table(tmp_path):
    path=tmp_path/'schema.sqlite3';upgrade_database(path);engine=create_sqlite_engine(path)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql('CREATE TABLE undeclared_test_table (id INTEGER PRIMARY KEY)')
            with pytest.raises(AssertionError): assert_schema_matches_metadata(connection)
    finally: engine.dispose()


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


def test_failed_upgrade_rolls_back_ddl_and_can_be_retried(tmp_path):
    path = tmp_path / "old.sqlite3"
    engine = create_sqlite_engine(path)
    try:
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).parents[1] / "newsrs" / "migrations"))
        with engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            config.attributes["connection"] = connection
            command.upgrade(config, "0001_feeds_articles")
            connection.execute(text("INSERT INTO feeds (id, url, title, enabled, created_at, updated_at) "
                                    "VALUES ('f', 'https://example.org/', 'Test', 1, 'x', 'x')"))
            connection.execute(text("INSERT INTO articles (id, feed_id, identity_key, external_id, title, created_at, updated_at) "
                                    "VALUES ('a', 'f', 'a', 'same', 'A', 'x', 'x'), ('b', 'f', 'b', 'same', 'B', 'x', 'x')"))
        with pytest.raises(IntegrityError):
            upgrade_database(path)
        with engine.begin() as connection:
            assert "last_fetched_at" not in {item[1] for item in connection.exec_driver_sql("PRAGMA table_info(feeds)")}
            assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "0001_feeds_articles"
            assert connection.execute(text("SELECT count(*) FROM articles")).scalar_one() == 2
            connection.execute(text("UPDATE articles SET external_id = NULL WHERE id = 'b'"))
        upgrade_database(path)
        with engine.connect() as connection:
            assert "last_fetched_at" in {item[1] for item in connection.exec_driver_sql("PRAGMA table_info(feeds)")}
            assert connection.execute(text("SELECT count(*) FROM articles")).scalar_one() == 2
    finally:
        engine.dispose()
