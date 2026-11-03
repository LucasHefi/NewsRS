"""Apply database migrations explicitly via ``python -m newsrs.migrate``."""
from pathlib import Path
import os

from alembic import command
from alembic.config import Config

from newsrs.db import create_sqlite_engine, default_database_path


def upgrade_on_connection(connection) -> None:
    """Apply migrations on a caller-owned SQLite transaction."""
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


def upgrade_database(path: Path) -> None:
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    engine = create_sqlite_engine(path)
    try:
        with engine.begin() as connection:
            # SQLite otherwise autocommits DDL before a write starts, leaving a
            # partially applied migration when a later step fails.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            upgrade_on_connection(connection)
    finally:
        engine.dispose()


if __name__ == "__main__":
    db_path = default_database_path()
    upgrade_database(db_path)
    print(f"Databáze je připravená: {db_path}")
