"""User-confirmed local upgrade with a verified, restorable backup."""
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile
import time
from uuid import uuid4

from alembic.script import ScriptDirectory

from newsrs import backup_bundle
from newsrs.db import create_sqlite_engine
from newsrs.local_ui_error import LocalUIError
from newsrs.migrate import upgrade_on_connection


def previous_revision(path: Path) -> str:
    """Read and validate a supported previous revision without changing it."""
    if path.is_symlink() or not path.is_file():
        raise LocalUIError('Databázi nelze bezpečně aktualizovat.')
    try:
        script = ScriptDirectory(str(Path(__file__).parent / 'migrations'))
        head = script.get_current_head()
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            versions = db.execute('SELECT version_num FROM alembic_version').fetchall()
        if (head != backup_bundle.SCHEMA or len(versions) != 1 or len(versions[0]) != 1
                or versions[0][0] not in backup_bundle.RESTORE_SCHEMAS or versions[0][0] == head):
            raise ValueError('unsupported revision')
        revision = versions[0][0]
        list(script.iterate_revisions(head, revision))
        return revision
    except Exception:
        raise LocalUIError('Databáze nemá očekávané schéma nebo ji nelze bezpečně aktualizovat.') from None


@contextmanager
def quiet_music(root: Path):
    """Exclude the known watcher and sandboxed music worker during migration."""
    with ExitStack() as stack:
        for name in ('.music-watch.lock', '.music-worker.lock'):
            try:
                fd = os.open(root / name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            except OSError:
                raise LocalUIError('Zámek hudebního procesu nelze bezpečně otevřít.') from None
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_nlink != 1):
                raise LocalUIError('Zámek hudebního procesu není bezpečný.')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LocalUIError('Nejprve ukončete hudební proces NewsRS.') from None
        yield


def _private_backup_directory(root: Path) -> Path:
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise LocalUIError('Datová složka aplikace není soukromá.')
        try:
            os.mkdir('backups', 0o700, dir_fd=fd)
        except FileExistsError:
            pass
        backup_fd = os.open('backups', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        try:
            info = os.fstat(backup_fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise LocalUIError('Složka záloh není soukromá.')
        finally:
            os.close(backup_fd)
    finally:
        os.close(fd)
    return root / 'backups'


def _ensure_idle(connection, revision: str) -> None:
    # Supported versions all contain these job tables.
    now = datetime.now(timezone.utc)
    stamp = now.isoformat(timespec='microseconds').replace('+00:00', 'Z')
    if connection.exec_driver_sql(
        "SELECT 1 FROM generation_jobs WHERE status IN ('running','cancel_requested') AND lease_until>? LIMIT 1",
        (stamp,)).first():
        raise LocalUIError('Nejprve ukončete rozpracované generování hudby.')
    rows = connection.exec_driver_sql(
        "SELECT created_at,timeout_seconds FROM lyric_generations WHERE status='running'").all()
    for created_at, timeout in rows:
        try:
            created = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if now <= created + timedelta(seconds=int(timeout) + 10):
                raise LocalUIError('Nejprve dokončete generování textu.')
        except (ValueError, TypeError, OverflowError, AttributeError):
            raise LocalUIError('Stav generování textu nelze bezpečně ověřit.') from None
    if int(revision[:4]) >= 17 and connection.exec_driver_sql(
        'SELECT 1 FROM playlist_playback_lease WHERE expires_unix>? LIMIT 1', (time.time(),)).first():
        raise LocalUIError('Nejprve zastavte přehrávání playlistu.')


def upgrade_with_backup(path: Path, revision: str) -> Path:
    """Freeze writes, verify a backup by restoring it, then migrate transactionally."""
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise LocalUIError('Databázový soubor není bezpečný pro aktualizaci.')
    identity = (info.st_dev, info.st_ino)
    archive = None
    with quiet_music(path.parent):
        engine = create_sqlite_engine(path)
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql('BEGIN IMMEDIATE')
                current = connection.exec_driver_sql('SELECT version_num FROM alembic_version').all()
                later = path.lstat()
                if current != [(revision,)] or (later.st_dev, later.st_ino) != identity:
                    raise LocalUIError('Databáze se mezitím změnila. Spusťte NewsRS znovu.')
                _ensure_idle(connection, revision)
                directory = _private_backup_directory(path.parent)
                archive = directory / (str(uuid4()) + '.zip')
                backup_bundle.create_backup(path.parent, archive, source_schema=revision)
                # Verify the actual archive through the normal restore path on a
                # disposable copy; no restored files replace the source data.
                with tempfile.TemporaryDirectory(prefix='.newsrs-upgrade-check-', dir=directory) as temporary:
                    backup_bundle.restore_backup(archive, Path(temporary) / 'verified')
                upgrade_on_connection(connection)
                if connection.exec_driver_sql('PRAGMA foreign_key_check').first() is not None:
                    raise LocalUIError('Kontrola vazeb po převodu neprošla.')
                if connection.exec_driver_sql('PRAGMA integrity_check').all() != [('ok',)]:
                    raise LocalUIError('Kontrola databáze po převodu neprošla.')
        except Exception as exc:
            if isinstance(exc, LocalUIError):
                detail = str(exc)
            else:
                detail = 'Zálohu nebo aktualizaci se nepodařilo dokončit.'
            if archive is not None and archive.is_file():
                detail += f' Místní záloha je uložena: {archive}'
            raise LocalUIError(detail) from exc
        finally:
            engine.dispose()
    return archive


@contextmanager
def progress_dialog():
    process = subprocess.Popen(['zenity', '--progress', '--title=NewsRS – aktualizace',
        '--text=Vytvářím a ověřuji zálohu, potom aktualizuji data. Může to chvíli trvat.',
        '--pulsate', '--no-cancel', '--auto-close'], stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        if process.stdin:
            process.stdin.close()
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
