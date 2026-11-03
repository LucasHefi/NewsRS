"""Serve the built UI and API together on loopback for local development."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from alembic.script import ScriptDirectory
from fastapi.staticfiles import StaticFiles

from newsrs.db import default_database_path
from newsrs.local_ui_error import LocalUIError


def check_database(path: Path) -> None:
    """Read the migration marker without creating or migrating a database."""
    if not path.is_file():
        raise LocalUIError('Databáze není připravená. Nejprve výslovně spusťte migrace.')
    try:
        expected = ScriptDirectory(str(Path(__file__).parent / 'migrations')).get_current_head()
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as database:
            versions = [row[0] for row in database.execute('SELECT version_num FROM alembic_version')]
    except (OSError, sqlite3.Error, ValueError):
        raise LocalUIError('Stav databáze nelze ověřit. Před opravou zkontrolujte zálohu.') from None
    if expected is None or versions != [expected]:
        raise LocalUIError('Databáze nemá očekávané schéma. Zkontrolujte zálohu a výslovně spusťte migrace.')


def mount_web(application, web_dir: Path) -> Path:
    """Mount only a supplied build directory after the API's existing routes."""
    try:
        root = web_dir.expanduser().resolve(strict=True)
        if not root.is_dir() or not (root / 'index.html').is_file():
            raise OSError
    except (OSError, RuntimeError):
        raise LocalUIError('Sestavené rozhraní nebylo nalezeno. Nejprve sestavte frontend.') from None
    application.mount('/', StaticFiles(directory=str(root), html=True, follow_symlink=False), name='local-web')
    return root


def main() -> int:
    default_web = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'
    parser = argparse.ArgumentParser(description='Spustit lokální API a sestavené rozhraní na 127.0.0.1:18765.')
    parser.add_argument('--web-dir', type=Path, default=default_web,
                        help='Složka sestaveného rozhraní; výchozí je frontend/dist v projektu.')
    args = parser.parse_args()
    try:
        check_database(default_database_path())
        # Import only after the read-only preflight; no scheduler starts here.
        from newsrs.main import app
        mount_web(app, args.web_dir)
    except (LocalUIError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    import uvicorn
    try:
        if sys.platform.startswith('linux'):
            from newsrs.app_lock import desktop_lock
            with desktop_lock(default_database_path()):
                check_database(default_database_path())
                uvicorn.run(app, host='127.0.0.1', port=18765, log_level='info')
        else:
            # The desktop upgrade/lock path is Linux-only; do not claim that
            # this development server coordinates with it on other systems.
            uvicorn.run(app, host='127.0.0.1', port=18765, log_level='info')
    except (LocalUIError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
