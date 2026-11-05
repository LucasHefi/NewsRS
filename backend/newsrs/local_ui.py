"""Serve the built UI and API together on loopback for local development."""
import argparse
from contextlib import closing, nullcontext
import os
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
    parser.add_argument('--access-file', type=Path,
                        help='Volitelné heslo pro experimentální SSH přístup: soukromý soubor vytvořený local_access.')
    parser.add_argument('--use-original-data', action='store_true', help='Výslovně zrušit výběr obnovy a použít původní data.')
    args = parser.parse_args()
    base_database = default_database_path()
    try:
        from newsrs.dataset_selection import marker_path
        if not base_database.parent.is_dir() or (not base_database.is_file() and not os.path.lexists(marker_path(base_database.parent))):
            check_database(base_database)
        if sys.platform.startswith('linux') or sys.platform == 'win32':
            from newsrs.app_lock import desktop_lock
            lock = desktop_lock(base_database)
        else:
            # Other systems have not yet been given a verified desktop lock.
            lock = nullcontext()
        with lock:
            from newsrs.dataset_selection import DatasetSelectionError, configure_launcher, reset_to_original
            try:
                if args.use_original_data:
                    os.environ.pop('NEWSRS_BASE_DATA_DIR', None)
                    reset_to_original()
                configure_launcher()
            except (DatasetSelectionError, OSError) as error:
                raise LocalUIError('Vybraná obnovená data nelze bezpečně otevřít. Původní data nebyla změněna.') from error
            check_database(default_database_path())
            # Import only after the read-only preflight; no scheduler starts here.
            from newsrs.main import app
            if args.access_file is not None:
                from newsrs.local_access import AccessControl, load_access_file
                app.state.access_control = AccessControl(*load_access_file(args.access_file), database=default_database_path())
                app.state.access_origin = 'http://newsrs.localhost:18765'
            mount_web(app, args.web_dir)
            import uvicorn
            from newsrs.running_dataset import publish_running_dataset
            with publish_running_dataset(base_database.parent, default_database_path().parent):
                uvicorn.run(app, host='127.0.0.1', port=18765, log_level='info', proxy_headers=False, access_log=False)
    except (LocalUIError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
