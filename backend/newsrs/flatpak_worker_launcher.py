"""Visible host-side launcher for the Flatpak prototype's separate music watcher."""
import argparse
import os
from pathlib import Path
import select
import subprocess
import sys
import time

from newsrs.desktop_launcher import dialog
from newsrs.local_ui import LocalUIError, check_database
from newsrs.music_watch_status import observe


APP_ID = 'io.github.LucasHefi.NewsRS'


def default_data_dir() -> Path:
    return Path.home() / '.var/app' / APP_ID / 'data/newsrs'


def choose_default_data_dir(root: Path) -> Path | None:
    """Never guess the running app's dataset from a next-launch selection."""
    from newsrs.dataset_selection import MARKER
    from newsrs.running_dataset import running_dataset
    active = running_dataset(root)
    if active is not None:
        return active
    if not os.path.lexists(root / MARKER):
        return root
    if not dialog('question', 'Po výběru obnovených dat zvolte složku, kterou právě používá NewsRS.\n\n'
                  'Její úplná cesta je v Nastavení u zálohy a obnovy. '
                  'Složka pro příští spuštění může být jiná než právě používaná.\n\n'
                  'Chcete vybrat složku pro hudební proces?', ok_label='Vybrat složku'):
        return None
    result = subprocess.run(['zenity', '--file-selection', '--directory',
                             '--title=NewsRS – složka používaných dat', f'--filename={root}/'],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, check=False)
    if result.returncode == 1:
        return None
    value = result.stdout.rstrip('\n')
    if result.returncode or not value or '\n' in value or '\r' in value:
        raise LocalUIError('Složku pro hudební proces nelze vybrat.')
    return Path(value)


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        process.wait()
        return
    process.terminate()
    try:
        process.wait(timeout=25)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def run(root: Path) -> int:
    if not root.is_absolute():
        raise LocalUIError('Datová složka musí být zadaná absolutní cestou.')
    check_database(root / 'newsrs.sqlite3')
    state = observe(root)
    if state['state'] in {'recent', 'stale'}:
        raise LocalUIError('Hudební proces pro tuto databázi už běží.')
    read_fd, write_fd = os.pipe()
    worker = None
    control = None
    try:
        env = dict(os.environ, NEWSRS_DATA_DIR=str(root))
        worker = subprocess.Popen([sys.executable, '-s', '-m', 'newsrs.music_watch', '--run',
                                   '--ready-fd', str(write_fd), '--parent-pid', str(os.getpid())],
                                  env=env, pass_fds=(write_fd,), stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(write_fd)
        write_fd = -1
        ready, _, _ = select.select([read_fd], [], [], 10)
        if not ready or os.read(read_fd, 1) != b'1' or worker.poll() is not None:
            raise LocalUIError('Hudební proces se nepodařilo spustit. Zkontrolujte datovou složku.')
        if observe(root)['state'] != 'recent':
            raise LocalUIError('Stav hudebního procesu se nepodařilo ověřit.')
        control = subprocess.Popen([sys.executable, '-s', '-m', 'newsrs.parent_guard', str(os.getpid()),
            'zenity', '--info', '--title=NewsRS – hudební proces',
            '--text=Hudební proces pro Flatpak NewsRS běží. Úlohy vyřizuje podle fronty.\n\n'
                   'Tlačítko proces ukončí; rozpracované generování se tím přeruší.',
            '--no-markup', '--ok-label=Ukončit hudební proces'])
        while worker.poll() is None and control.poll() is None:
            time.sleep(0.2)
        if worker.poll() is not None:
            raise LocalUIError('Hudební proces neočekávaně skončil.')
        return 0
    finally:
        os.close(read_fd)
        if write_fd >= 0:
            os.close(write_fd)
        if control is not None and control.poll() is None:
            stop(control)
        if worker is not None:
            stop(worker)


def main() -> int:
    parser = argparse.ArgumentParser(description='Spustit oddělený hudební proces pro Flatpak NewsRS.')
    parser.add_argument('--data-dir', type=Path, default=None,
                        help='Jiná existující soukromá datová složka NewsRS.')
    args = parser.parse_args()
    try:
        root = args.data_dir if args.data_dir is not None else choose_default_data_dir(default_data_dir())
        return 0 if root is None else run(root)
    except (LocalUIError, OSError, ValueError) as exc:
        try:
            dialog('error', f'Hudební proces nelze spustit: {exc}')
        except OSError:
            print(f'Hudební proces nelze spustit: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
