"""Launch the packaged local web UI with an explicit first-run database setup."""
import argparse
from contextlib import closing, contextmanager
import fcntl
import os
from pathlib import Path
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time

import uvicorn

from newsrs.db import default_database_path
from newsrs.local_ui import LocalUIError, check_database, mount_web
from newsrs.migrate import upgrade_database


def dialog(kind: str, message: str, *, ok_label: str | None = None) -> bool:
    args = ['zenity', f'--{kind}', '--title=NewsRS – prototyp', f'--text={message}', '--no-markup']
    if ok_label:
        args.append(f'--ok-label={ok_label}')
    return subprocess.run(args, check=False).returncode == 0


def prepare_database(path: Path) -> bool:
    """Create a new database only after confirmation; never upgrade an existing one."""
    if os.path.lexists(path):
        check_database(path)
        return True
    if not dialog('question', 'Pro první spuštění je potřeba vytvořit místní databázi. Vytvořit ji?', ok_label='Vytvořit'):
        return False
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Build the complete database privately first. A hard link installs it only
    # if the final path is still absent, so a racing file is never migrated.
    with tempfile.TemporaryDirectory(prefix='.newsrs-init-', dir=path.parent) as directory:
        candidate = Path(directory) / 'newsrs.sqlite3'
        try:
            upgrade_database(candidate)
        except Exception as exc:
            raise LocalUIError('Novou databázi se nepodařilo připravit.') from exc
        with closing(sqlite3.connect(candidate)) as connection:
            busy, _, _ = connection.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            if busy:
                raise LocalUIError('Databázi se nepodařilo bezpečně připravit.')
        check_database(candidate)
        try:
            os.link(candidate, path)
        except FileExistsError as exc:
            raise LocalUIError('Databáze mezitím vznikla. Spusťte NewsRS znovu.') from exc
    return True


@contextmanager
def desktop_lock(path: Path):
    """Avoid starting two desktop processes on the same data directory."""
    lock_path = path.parent / '.newsrs-desktop.lock'
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise LocalUIError('Zámek aplikace není běžný soubor.')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LocalUIError('NewsRS už s touto databází běží.') from exc
        yield
    finally:
        os.close(fd)


def run(web_dir: Path) -> int:
    # Validate the build before asking to create or opening any user data.
    if not (web_dir / 'index.html').is_file():
        raise LocalUIError('Sestavené rozhraní není dostupné.')
    database = default_database_path()
    if not prepare_database(database):
        return 0
    with desktop_lock(database):
        return serve_web(web_dir)


def serve_web(web_dir: Path) -> int:
    from newsrs.main import app

    mount_web(app, web_dir)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(128)
        address = f'http://127.0.0.1:{listener.getsockname()[1]}'
        app.state.desktop_origin = address
        config = uvicorn.Config(app, host='127.0.0.1', log_level='warning')
        server = uvicorn.Server(config)
        errors: list[BaseException] = []

        def serve() -> None:
            try:
                server.run(sockets=[listener])
            except BaseException as exc:
                errors.append(exc)

        thread = threading.Thread(target=serve, name='newsrs-local-server', daemon=True)
        thread.start()
        deadline = time.monotonic() + 20
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        if not server.started or not thread.is_alive():
            server.should_exit = True
            thread.join(timeout=35)
            raise LocalUIError('Místní službu se nepodařilo spustit.') from (errors[0] if errors else None)
        try:
            # The listening socket remains ours while the browser opens; no
            # unrelated service can take over the selected port in between.
            process = subprocess.Popen(['xdg-open', address], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       start_new_session=True)
            threading.Thread(target=process.wait, daemon=True).start()
            dialog('info', f'NewsRS běží v prohlížeči na adrese {address}.\n\n'
                   'Tímto tlačítkem aplikaci ukončíte. Rozpracované generování hudby může pokračovat '
                   'na pozadí. Vysílání zastavte v OBS.',
                   ok_label='Ukončit NewsRS')
        finally:
            server.should_exit = True
            thread.join(timeout=35)
        if thread.is_alive() or errors:
            raise LocalUIError('Místní službu se nepodařilo řádně ukončit.') from (errors[0] if errors else None)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description='Spuštění místního prototypu NewsRS')
    parser.add_argument('--web-dir', required=True, type=Path)
    args = parser.parse_args()
    try:
        return run(args.web_dir)
    except (LocalUIError, OSError, sqlite3.Error) as exc:
        try:
            dialog('error', f'NewsRS nelze spustit: {exc}')
        except OSError:
            print(f'NewsRS nelze spustit: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
