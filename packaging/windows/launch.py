"""Internal Windows prototype launcher; no implicit upgrades of existing data."""
import os
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile


def initialize_database(path: Path) -> None:
    """Install only a completed fresh database; never replace existing data."""
    from newsrs.dataset_selection import marker_path
    from newsrs.local_ui import check_database
    from newsrs.local_ui_error import LocalUIError
    from newsrs.migrate import upgrade_database

    with tempfile.TemporaryDirectory(prefix='.newsrs-init-', dir=path.parent) as directory:
        candidate = Path(directory) / 'newsrs.sqlite3'
        try:
            upgrade_database(candidate)
            with closing(sqlite3.connect(candidate)) as connection:
                busy, _, _ = connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
                if busy:
                    raise LocalUIError('Novou databázi nelze bezpečně dokončit.')
            check_database(candidate)
            if os.path.lexists(marker_path(path.parent)):
                raise LocalUIError('Výběr dat se mezitím změnil. Spusťte NewsRS znovu.')
            # Hard-link creation is exclusive: unlike replacement it cannot
            # overwrite a file created since the initial check.
            os.link(candidate, path)
        except FileExistsError as error:
            raise LocalUIError('Databáze mezitím vznikla. Spusťte NewsRS znovu.') from error
        except LocalUIError:
            raise
        except Exception as error:
            raise LocalUIError('Novou databázi se nepodařilo připravit.') from error


def main():
    root = Path(__file__).resolve().parent
    sys.path.insert(0, str(root / 'app' / 'backend'))
    if sys.platform != 'win32':
        print('Tento prototyp je určený pro Windows.', file=sys.stderr)
        return 2
    local_app_data = os.environ.get('LOCALAPPDATA')
    if not os.environ.get('NEWSRS_DATA_DIR'):
        if not local_app_data:
            print('Nelze určit složku místních dat.', file=sys.stderr)
            return 2
        os.environ['NEWSRS_DATA_DIR'] = str(Path(local_app_data) / 'NewsRS-prototype')
    from newsrs.app_lock import desktop_lock
    from newsrs.dataset_selection import marker_path
    from newsrs.db import default_database_path
    from newsrs.local_ui_error import LocalUIError
    database = default_database_path()
    try:
        if not database.parent.exists():
            from newsrs.windows_files import create_private_directory, hold_directory
            database.parent.parent.mkdir(parents=True, exist_ok=True)
            with hold_directory(database.parent.parent):
                try: create_private_directory(database.parent)
                except FileExistsError: pass
        with desktop_lock(database):
            if not os.path.lexists(database) and not os.path.lexists(marker_path(database.parent)):
                initialize_database(database)
            if os.path.lexists(database):
                from newsrs.local_ui import check_database
                check_database(database)
    except (LocalUIError, OSError) as error:
        print(f'Data nelze připravit: {error}', file=sys.stderr)
        return 2
    print('NewsRS se spouští. V prohlížeči otevřete http://127.0.0.1:18765/', flush=True)
    print('Pro řádné ukončení stiskněte Ctrl+C v tomto okně. Data zůstávají v místní složce uživatele.', flush=True)
    from newsrs.local_ui import main as serve
    sys.argv = [sys.argv[0], '--web-dir', str(root / 'app' / 'web')]
    return serve()


if __name__ == '__main__':
    raise SystemExit(main())
