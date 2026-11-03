"""Apply database migrations explicitly via ``python -m newsrs.migrate``."""
from pathlib import Path
import os
import sys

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


def main() -> int:
    from newsrs.local_ui_error import LocalUIError
    db_path = default_database_path()
    try:
        if sys.platform.startswith('linux') or sys.platform == 'win32':
            from newsrs.app_lock import desktop_lock
            # The lock resides beside the database; do not create the database
            # itself until the exclusive application lock is held.
            db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with desktop_lock(db_path):
                if sys.platform.startswith('linux'):
                    from newsrs.music_lock import quiet_music
                    with quiet_music(db_path.parent):
                        upgrade_database(db_path)
                else:
                    upgrade_database(db_path)
        else:
            upgrade_database(db_path)
    except LocalUIError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(f"Databáze je připravená: {db_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
