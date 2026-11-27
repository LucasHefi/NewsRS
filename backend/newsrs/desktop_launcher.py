"""Launch the packaged local web UI with an explicit first-run database setup."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

import uvicorn

from newsrs.db import default_database_path
from newsrs.app_lock import desktop_lock
from newsrs.local_ui import LocalUIError, check_database, mount_web
from newsrs.migrate import upgrade_database


def dialog(kind: str, message: str, *, ok_label: str | None = None) -> bool:
    args = ['zenity', f'--{kind}', '--title=NewsRS – prototyp', f'--text={message}', '--no-markup']
    if kind == 'question':
        args.append('--default-cancel')
    if ok_label:
        args.append(f'--ok-label={ok_label}')
    return subprocess.run(args, check=False).returncode == 0


def prepare_database(path: Path, *, allow_upgrade: bool = False) -> bool:
    """Prepare data only after confirmation; upgrade requires the UI lock."""
    if os.path.lexists(path):
        try:
            check_database(path)
        except LocalUIError:
            if not allow_upgrade:
                raise
            from newsrs.desktop_upgrade import previous_revision, progress_dialog, upgrade_with_backup
            revision = previous_revision(path)
            if not dialog('question',
                'Tato verze potřebuje aktualizovat místní data. Nejdříve ukončete předchozí NewsRS, '
                'hudební proces a přehrávání.\n\n'
                'Vytvoří a zkušebně obnoví se nešifrovaná místní záloha databáze, skladeb a médií. '
                'Modely a přístupové údaje nezahrnuje. Ověření potřebuje další místo na disku.\n\n'
                'Pokračovat v aktualizaci?', ok_label='Zálohovat a aktualizovat'):
                return False
            with progress_dialog():
                archive = upgrade_with_backup(path, revision)
            check_database(path)
            dialog('info', f'Data byla aktualizována. Místní záloha je uložena:\n{archive}')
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


def run(web_dir: Path, native_window: Path | None = None) -> int:
    # Validate the build before asking to create or opening any user data.
    if not (web_dir / 'index.html').is_file():
        raise LocalUIError('Sestavené rozhraní není dostupné.')
    base_database = default_database_path()

    def prepare_and_serve() -> int:
        from newsrs.dataset_selection import DatasetSelectionError, configure_launcher, reset_to_original
        try:
            configure_launcher()
        except (DatasetSelectionError, OSError):
            if not dialog('question', 'Vybraná obnovená data nelze bezpečně otevřít. Původní data nebyla změněna.\n\nChcete zrušit výběr obnovených dat a spustit původní data?', ok_label='Spustit původní data'):
                return 0
            try:
                reset_to_original()
                configure_launcher()
            except (DatasetSelectionError, OSError) as recovery_error:
                raise LocalUIError('Původní data nelze bezpečně otevřít. Před opravou zkontrolujte zálohu.') from recovery_error
        database = default_database_path()
        if not prepare_database(database, allow_upgrade=os.path.lexists(database)):
            return 0
        check_database(database)
        from newsrs.running_dataset import publish_running_dataset
        with publish_running_dataset(base_database.parent, database.parent):
            return serve_web(web_dir, native_window)

    if base_database.parent.is_dir():
        # The shared lock is held before resolving the next selection, so two
        # launchers cannot start different datasets from the same installation.
        with desktop_lock(base_database):
            return prepare_and_serve()
    # Preserve first-run cancellation without creating a directory or lock.
    if not prepare_database(base_database):
        return 0
    with desktop_lock(base_database):
        return prepare_and_serve()


def show_native_window(binary: Path, address: str, server_thread: threading.Thread) -> None:
    with subprocess.Popen([str(binary), address], stdin=subprocess.PIPE) as window:
        try:
            while server_thread.is_alive():
                try:
                    status = window.wait(timeout=0.25)
                    if status != 0:
                        raise LocalUIError('Desktopové okno se nepodařilo spustit.')
                    return
                except subprocess.TimeoutExpired:
                    continue
            raise LocalUIError('Místní služba předčasně skončila.')
        finally:
            if window.stdin is not None:
                window.stdin.close()
            try:
                window.wait(timeout=5)
            except subprocess.TimeoutExpired:
                window.terminate()
                try:
                    window.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    window.kill()


def serve_web(web_dir: Path, native_window: Path | None = None) -> int:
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
            if native_window is not None:
                show_native_window(native_window, address, thread)
            else:
                process = subprocess.Popen(['xdg-open', address], stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, start_new_session=True)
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
    parser.add_argument('--native-window', type=Path)
    args = parser.parse_args()
    try:
        return run(args.web_dir, args.native_window)
    except (LocalUIError, OSError, sqlite3.Error) as exc:
        try:
            dialog('error', f'NewsRS nelze spustit: {exc}')
        except OSError:
            print(f'NewsRS nelze spustit: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
