"""Create a consistent SQLite-only snapshot without overwriting existing files."""
import os
from pathlib import Path
import sqlite3
import tempfile
from contextlib import closing


def backup_database(source: Path, destination: Path) -> None:
    source = source.expanduser().resolve(strict=True)
    destination = destination.expanduser().absolute()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp_name = tempfile.mkstemp(prefix=".newsrs-backup-", suffix=".sqlite3", dir=destination.parent)
    os.close(fd)
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as origin:
            with closing(sqlite3.connect(temp_name)) as target:
                origin.backup(target)
                if target.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise RuntimeError("SQLite backup integrity check failed")
                target.execute("PRAGMA journal_mode=DELETE")
        # Hard-link publication is atomic and fails if the destination appeared.
        os.link(temp_name, destination)
    finally:
        os.unlink(temp_name)
