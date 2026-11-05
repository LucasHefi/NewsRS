"""Choose a restored dataset at the next local launch without replacing data.

The launcher freezes the chosen directory for its entire process lifetime.
The selection is not an access control boundary against other processes
running as the same user.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from uuid import UUID, uuid4

from newsrs.db import default_database_path

MARKER = '.newsrs-dataset-selection.json'
LOCK = '.newsrs-dataset-selection.lock'
MAX_MARKER = 4096
WINDOWS_STATE_DIR = '.newsrs-selection'


class DatasetSelectionError(Exception):
    pass


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _valid_relative(value):
    if value == '':
        return True
    if not isinstance(value, str) or len(value) > 1024:
        return False
    parts = value.split('/')
    return len(parts) <= 16 and len(parts) % 2 == 0 and all(
        parts[index] == 'restores' and _uuid(parts[index + 1]) for index in range(0, len(parts), 2))


def _private_directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise DatasetSelectionError('Datová složka není soukromá nebo není bezpečná.')


def _base():
    return Path(os.environ.get('NEWSRS_BASE_DATA_DIR') or default_database_path().parent).absolute()


def marker_path(base):
    return base / WINDOWS_STATE_DIR / MARKER if sys.platform == 'win32' else base / MARKER


def _verify_dataset(base, relative):
    if not _valid_relative(relative):
        raise DatasetSelectionError('Umístění obnovených dat není platné.')
    if sys.platform == 'win32':
        from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
        current = base
        with hold_directory_tree(Path(base.anchor), base):
            for part in relative.split('/') if relative else ():
                current = current / part
                with hold_directory_tree(base, current):
                    require_private_directory_acl(current)
            with hold_directory_tree(base, current):
                fd = open_existing_regular_file(current / 'newsrs.sqlite3', allow_writers=True)
                try:
                    _check_dataset_database(current / 'newsrs.sqlite3')
                finally:
                    os.close(fd)
        return current
    _private_directory(base)
    current = base
    for part in relative.split('/') if relative else ():
        current = current / part
        _private_directory(current)
    path = current / 'newsrs.sqlite3'
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        raise DatasetSelectionError('Databázi obnovených dat nelze bezpečně otevřít.')
    _check_dataset_database(path)
    return current


def _check_dataset_database(path):
    from newsrs.local_ui import check_database
    from newsrs.local_ui_error import LocalUIError
    try:
        check_database(path)
    except LocalUIError as error:
        # A selected dataset may predate a later application update. The
        # desktop launcher must still offer its normal backup-before-upgrade
        # flow; unknown or future schemas remain refused.
        from newsrs.desktop_upgrade import previous_revision
        try:
            previous_revision(path)
        except LocalUIError:
            raise DatasetSelectionError('Databázi vybraných dat nelze ověřit pro tuto verzi aplikace.') from error


@contextmanager
def _locked(base):
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        import hashlib
        from newsrs.windows_files import create_private_directory, hold_directory_tree, require_private_directory_acl
        with hold_directory_tree(Path(base.anchor), base):
            directory = base / WINDOWS_STATE_DIR
            try: create_private_directory(directory)
            except FileExistsError: pass
            with hold_directory_tree(base, directory):
                require_private_directory_acl(directory)
                kernel = ctypes.WinDLL('kernel32', use_last_error=True)
                kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
                kernel.CreateMutexW.restype = wintypes.HANDLE
                kernel.CloseHandle.argtypes = [wintypes.HANDLE]
                name = 'Global\\NewsRS-selection-' + hashlib.sha256(str(base).casefold().encode('utf-8', 'surrogatepass')).hexdigest()
                ctypes.set_last_error(0)
                handle = kernel.CreateMutexW(None, False, name)
                error = ctypes.get_last_error()
                if not handle: raise OSError('Selection lock cannot be created')
                try:
                    if error == 183: raise DatasetSelectionError('Jiné okno právě mění výběr dat. Zkuste to znovu.')
                    yield directory
                finally:
                    kernel.CloseHandle(handle)
        return
    if not sys.platform.startswith('linux'):
        raise DatasetSelectionError('Výběr obnovených dat je zatím dostupný pouze na Linuxu.')
    import fcntl
    _private_directory(base)
    parent = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise DatasetSelectionError('Zámek výběru dat není bezpečný.')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise DatasetSelectionError('Jiné okno právě mění výběr dat. Zkuste to znovu.') from None
            try:
                yield parent
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def _read(parent):
    if sys.platform == 'win32':
        from newsrs.windows_files import open_existing_regular_file
        try: fd = open_existing_regular_file(parent / MARKER)
        except FileNotFoundError: return {'relative': '', 'revision': None}
        try:
            info = os.fstat(fd)
            if info.st_size > MAX_MARKER:
                raise DatasetSelectionError('Záznam výběru dat není bezpečný.')
            raw = os.read(fd, MAX_MARKER + 1)
            if len(raw) != info.st_size:
                raise DatasetSelectionError('Záznam výběru dat nelze spolehlivě načíst.')
            return _parse_marker(raw)
        finally: os.close(fd)
    try:
        fd = os.open(MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:
        return {'relative': '', 'revision': None}
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_nlink != 1 or info.st_size > MAX_MARKER):
            raise DatasetSelectionError('Záznam výběru dat není bezpečný.')
        raw = os.read(fd, MAX_MARKER + 1)
        if len(raw) != info.st_size:
            raise DatasetSelectionError('Záznam výběru dat nelze spolehlivě načíst.')
        return _parse_marker(raw)
    finally:
        os.close(fd)


def _parse_marker(raw):
    def unique_pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('duplicate key')
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeDecodeError):
        raise DatasetSelectionError('Záznam výběru dat je poškozený.') from None
    if (not isinstance(value, dict) or set(value) != {'version', 'relative', 'revision'}
            or type(value['version']) is not int or value['version'] != 1 or not _valid_relative(value['relative']) or not _uuid(value['revision'])):
        raise DatasetSelectionError('Záznam výběru dat je poškozený.')
    return {'relative': value['relative'], 'revision': value['revision']}


def _write(base, state):
    raw = json.dumps({'version': 1, **state}, separators=(',', ':')).encode('utf-8')
    if sys.platform == 'win32':
        from newsrs.windows_files import flush_directory
        directory = base / WINDOWS_STATE_DIR
        fd, name = tempfile.mkstemp(prefix='.newsrs-selection-', dir=directory)
        try:
            with os.fdopen(fd, 'wb') as output:
                output.write(raw); output.flush(); os.fsync(output.fileno())
            os.replace(name, directory / MARKER)
            flush_directory(directory)
        finally:
            try: os.unlink(name)
            except FileNotFoundError: pass
        return
    fd, name = tempfile.mkstemp(prefix='.newsrs-selection-', dir=base)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(raw); output.flush(); os.fsync(output.fileno())
        os.replace(name, base / MARKER)
        directory = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def configure_launcher():
    """Freeze a validated selection before a local server or worker starts."""
    if not sys.platform.startswith('linux') and sys.platform != 'win32':
        return
    base = default_database_path().parent.absolute()
    os.environ['NEWSRS_BASE_DATA_DIR'] = str(base)
    os.environ['NEWSRS_DATASET_SWITCH_LAUNCHER'] = '1'
    # First run may not have created the root yet; there can be no selection.
    if not os.path.lexists(marker_path(base)):
        return
    with _locked(base) as parent:
        state = _read(parent)
        if state['relative']:
            active = _verify_dataset(base, state['relative'])
            os.environ['NEWSRS_DATA_DIR'] = str(active)


def selection_state():
    if os.environ.get('NEWSRS_DATASET_SWITCH_LAUNCHER') != '1':
        return {'supported': False, 'active': None, 'next': None, 'revision': None, 'active_directory': None}
    base = _base()
    active = default_database_path().parent.absolute()
    try:
        active_relative = active.relative_to(base).as_posix()
        active_relative = '' if active_relative == '.' else active_relative
        if not _valid_relative(active_relative):
            raise DatasetSelectionError('Aktivní datová složka není platná.')
        with _locked(base) as parent:
            state = _read(parent)
        return {'supported': True, 'active': active_relative, 'next': state['relative'], 'revision': state['revision'], 'active_directory': str(active)}
    except (OSError, ValueError) as error:
        raise DatasetSelectionError('Výběr dat nelze načíst.') from error


def reset_to_original():
    """Explicit recovery when an existing selection cannot be opened."""
    base = _base()
    try:
        with _locked(base):
            _verify_dataset(base, '')
            _write(base, {'relative': '', 'revision': str(uuid4())})
    except (OSError, ValueError) as error:
        raise DatasetSelectionError('Původní data nelze bezpečně připravit.') from error


def select_dataset(target, expected_revision):
    if os.environ.get('NEWSRS_DATASET_SWITCH_LAUNCHER') != '1':
        raise DatasetSelectionError('Toto spuštění nepodporuje výběr dat pro další start.')
    if target not in ('original', 'current') and not _uuid(target):
        raise DatasetSelectionError('Výběr obnovených dat není platný.')
    if expected_revision is not None and not _uuid(expected_revision):
        raise DatasetSelectionError('Verze výběru dat není platná.')
    base = _base()
    active = default_database_path().parent.absolute()
    try:
        active_relative = active.relative_to(base).as_posix()
        active_relative = '' if active_relative == '.' else active_relative
        if not _valid_relative(active_relative):
            raise DatasetSelectionError('Aktivní datová složka není platná.')
        relative = '' if target == 'original' else active_relative if target == 'current' else '/'.join(filter(None, (active_relative, 'restores', target)))
        with _locked(base) as parent:
            previous = _read(parent)
            if previous['revision'] != expected_revision:
                raise DatasetSelectionError('Výběr mezitím změnilo jiné okno. Obnovte stav.')
            _verify_dataset(base, relative)
            state = {'relative': relative, 'revision': str(uuid4())}
            _write(base, state)
        return {'supported': True, 'active': active_relative, 'next': relative, 'revision': state['revision'], 'active_directory': str(active)}
    except (OSError, ValueError) as error:
        raise DatasetSelectionError('Výběr nelze potvrdit. Před dalším pokusem obnovte stav.') from error
