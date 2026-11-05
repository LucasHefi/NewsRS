"""Internal Windows prototype launcher; no implicit upgrades of existing data."""
import os
from pathlib import Path
import sys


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
    from newsrs.dataset_selection import MARKER
    from newsrs.db import default_database_path
    from newsrs.local_ui_error import LocalUIError
    from newsrs.migrate import upgrade_database
    database = default_database_path()
    try:
        database.parent.mkdir(parents=True, exist_ok=True)
        with desktop_lock(database):
            if not os.path.lexists(database) and not os.path.lexists(database.parent / MARKER):
                # Reserve a fresh file under the application lock. Existing
                # databases are never silently migrated by this launcher.
                fd = os.open(database, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                upgrade_database(database)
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
