"""SQLite setup for local data; database creation is an explicit action."""
import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import URL


def default_database_path() -> Path:
    configured = os.environ.get("NEWSRS_DATA_DIR")
    data_dir = Path(configured).expanduser() if configured else Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "newsrs"
    return data_dir / "newsrs.sqlite3"


def create_sqlite_engine(path: Path) -> Engine:
    # URL.create avoids interpreting characters in local filenames as URL syntax.
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(path)), future=True)

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, _record):
        connection.create_function("newsrs_casefold", 1, lambda value: value.casefold() if value else "", deterministic=True)
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()

    return engine
