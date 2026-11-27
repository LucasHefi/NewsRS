"""Explicit, resumable downloads of a small pinned model manifest."""
from hashlib import sha256
import ctypes
import errno
import os
from pathlib import Path
import re
import stat
import sys
from threading import Event, Lock, Thread
from urllib.parse import urljoin, urlsplit

import httpx

from newsrs.db import default_database_path
from newsrs.model_catalog import FILES, MODEL_IDS, REPOSITORY, REVISION, ModelFile, files_for_model

BUFFER = 1024 * 1024
RESERVE = 128 * 1024 * 1024
ALLOWED_HOSTS = frozenset({"huggingface.co", "us.aws.cdn.hf.co", "eu.aws.cdn.hf.co", "cas-bridge.xethub.hf.co", "cdn-lfs.huggingface.co"})
_CAPACITY_ERRORS = (errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC))
_CAPACITY_MESSAGE = 'V úložišti modelů došlo místo nebo byla vyčerpána kvóta. Uvolněte místo a zkuste pokračovat v přípravě.'


class DownloadError(Exception):
    pass


class DownloadCancelled(Exception):
    pass


def _check_directory(fd: int) -> None:
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise DownloadError("Úložiště modelů není soukromé nebo bezpečně dostupné.")


def managed_directory_fd() -> int:
    base = default_database_path().parent
    try:
        fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            _check_directory(fd)
            for name in ('models', 'yue2-gguf', REVISION):
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                next_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                try:
                    _check_directory(next_fd)
                except Exception:
                    os.close(next_fd)
                    raise
                os.close(fd); fd = next_fd
            return fd
        except Exception:
            os.close(fd)
            raise
    except OSError:
        raise DownloadError("Úložiště modelů není bezpečně dostupné.") from None


def _safe_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (parsed.scheme == 'https' and parsed.hostname in ALLOWED_HOSTS and parsed.port in (None, 443)
                and not parsed.username and not parsed.password and not parsed.fragment)
    except ValueError:
        return False


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _digest(fd: int, cancel: Event, expected_size: int) -> str:
    digest = sha256()
    os.lseek(fd, 0, os.SEEK_SET)
    remaining = expected_size + 1
    while remaining:
        if cancel.is_set():
            raise DownloadCancelled()
        data = os.read(fd, min(BUFFER, remaining))
        if not data:
            break
        remaining -= len(data)
        if remaining == 0:
            raise DownloadError("Soubor modelu je větší než očekávaný.")
        digest.update(data)
    return digest.hexdigest()


def _open_owned(dir_fd: int, name: str, flags: int) -> int:
    try:
        fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=dir_fd)
    except OSError as error:
        if flags & os.O_CREAT and error.errno in _CAPACITY_ERRORS:
            raise DownloadError(_CAPACITY_MESSAGE) from None
        raise DownloadError("Soubor modelu nelze bezpečně otevřít.") from None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        os.close(fd)
        raise DownloadError("Soubor modelu nemá bezpečná oprávnění.")
    return fd


def _publish_model(directory: int, partial: str, destination: str) -> None:
    """Publish in one filesystem operation without replacing an existing file."""
    try:
        rename = ctypes.CDLL(None, use_errno=True).renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
    except (AttributeError, OSError):
        raise DownloadError('Tento systém nepodporuje bezpečné uložení modelu.') from None
    if rename(directory, os.fsencode(partial), directory, os.fsencode(destination), 1) != 0:
        failure = ctypes.get_errno()
        if failure in (errno.EEXIST, errno.ENOTEMPTY):
            raise DownloadError('Cílový soubor již existuje; nebyl přepsán.')
        if failure in _CAPACITY_ERRORS:
            raise DownloadError(_CAPACITY_MESSAGE)
        raise DownloadError('Model nelze bezpečně zveřejnit; rozpracovaná část zůstala zachována.')
    try:
        os.fsync(directory)
    except OSError:
        raise DownloadError('Model byl uložen, ale potvrzení zápisu selhalo; před dalším pokusem zkontrolujte jeho stav.') from None


def _recover_old_publication(directory: int, file: ModelFile, cancel: Event) -> None:
    """Finish the old link/unlink publication only for the exact verified pair."""
    partial = file.name + '.part'
    try:
        final_info = os.stat(file.name, dir_fd=directory, follow_symlinks=False)
        part_info = os.stat(partial, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    if (final_info.st_dev, final_info.st_ino) != (part_info.st_dev, part_info.st_ino):
        return
    if (not stat.S_ISREG(final_info.st_mode) or final_info.st_uid != os.getuid()
            or final_info.st_mode & 0o077 or final_info.st_nlink != 2 or final_info.st_size != file.size):
        raise DownloadError('Nedokončené uložení modelu není bezpečné.')
    fd = os.open(file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    try:
        before = os.fstat(fd)
        if (_signature(before) != _signature(final_info) or before.st_nlink != 2
                or _digest(fd, cancel, file.size) != file.sha256
                or _signature(before) != _signature(os.fstat(fd))):
            raise DownloadError('Nedokončené uložení modelu nelze ověřit.')
        current_final = os.stat(file.name, dir_fd=directory, follow_symlinks=False)
        current_part = os.stat(partial, dir_fd=directory, follow_symlinks=False)
        if (_signature(current_final) != _signature(before) or _signature(current_part) != _signature(before)
                or current_final.st_nlink != 2 or current_part.st_nlink != 2):
            raise DownloadError('Nedokončené uložení modelu se během kontroly změnilo.')
        if cancel.is_set():
            raise DownloadCancelled()
        os.unlink(partial, dir_fd=directory)
        try:
            os.fsync(directory)
        except OSError:
            raise DownloadError('Obnovení modelu nelze potvrdit; před dalším pokusem zkontrolujte jeho stav.') from None
    finally:
        os.close(fd)


def _transfer(client: httpx.Client, fd: int, file: ModelFile, offset: int, cancel: Event, report) -> None:
    url = f"https://huggingface.co/{REPOSITORY}/resolve/{REVISION}/{file.name}"
    headers = {"Accept-Encoding": "identity"}
    if offset:
        headers['Range'] = f'bytes={offset}-'
    for _ in range(6):
        if cancel.is_set():
            raise DownloadCancelled()
        if not _safe_url(url):
            raise DownloadError("Vydavatel přesměroval stahování na nepovolenou adresu.")
        with client.stream('GET', url, headers=headers) as response:
            # A cancelled request must not discard the existing partial when
            # a server ignores Range and answers with a full response.
            if cancel.is_set():
                raise DownloadCancelled()
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get('location')
                if not location:
                    raise DownloadError("Stahování nelze přesměrovat.")
                url = urljoin(url, location)
                continue
            if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                raise DownloadError("Nečekané kódování odpovědi při stahování.")
            if offset and response.status_code == 200:
                os.ftruncate(fd, 0); offset = 0
            elif offset and response.status_code == 206:
                match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('content-range', ''))
                if not match or int(match[1]) != offset or int(match[2]) != file.size - 1 or int(match[3]) != file.size:
                    raise DownloadError("Server vrátil neplatné pokračování stahování.")
            elif offset or response.status_code != 200:
                raise DownloadError("Vydavatel odmítl stažení modelu.")
            os.lseek(fd, offset, os.SEEK_SET)
            total = offset
            report(file.name, 'downloading', total)
            for chunk in response.iter_bytes(chunk_size=BUFFER):
                if cancel.is_set():
                    raise DownloadCancelled()
                if total + len(chunk) > file.size:
                    raise DownloadError("Stažená data překročila očekávanou velikost.")
                written = 0
                while written < len(chunk):
                    count = os.write(fd, chunk[written:])
                    if count <= 0:
                        raise DownloadError("Stažená data nelze uložit.")
                    written += count
                total += len(chunk)
                report(file.name, 'downloading', total)
            os.fsync(fd)
            if total != file.size:
                raise DownloadError("Stahování skončilo předčasně; lze je zopakovat.")
            return
    raise DownloadError("Příliš mnoho přesměrování při stahování.")


def _transfer_with_retry(client: httpx.Client, fd: int, file: ModelFile, cancel: Event, report) -> None:
    """Resume a validated partial on transport failures; caller verifies before publication."""
    for attempt in range(3):
        if cancel.is_set():
            raise DownloadCancelled()
        offset = os.fstat(fd).st_size
        if offset > file.size:
            raise DownloadError("Rozpracovaný soubor je větší než očekávaný model.")
        if offset == file.size:
            break
        try:
            _transfer(client, fd, file, offset, cancel, report)
            break
        except httpx.TransportError:
            if cancel.is_set():
                raise DownloadCancelled() from None
            if attempt == 2:
                raise DownloadError("Spojení opakovaně selhalo; rozpracovaný soubor zůstal zachován.") from None
            report(file.name, 'retrying', os.fstat(fd).st_size)
            if cancel.wait(attempt + 1):
                raise DownloadCancelled() from None
    # A transport error can arrive after the last bytes were written. Flush
    # even when a subsequent attempt sees a complete partial without reading.
    os.fsync(fd)


def download_one(client: httpx.Client, directory: Path | int, file: ModelFile, cancel: Event, report) -> None:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,199}\.gguf', file.name):
        raise DownloadError("Neplatný název souboru modelu.")
    dir_fd = os.dup(directory) if isinstance(directory, int) else os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    part_name = file.name + '.part'
    fd = None
    try:
        _recover_old_publication(dir_fd, file, cancel)
        try:
            fd = _open_owned(dir_fd, file.name, os.O_RDONLY)
        except DownloadError:
            try:
                os.stat(file.name, dir_fd=dir_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise
        if fd is not None:
            before = os.fstat(fd)
            report(file.name, 'verifying', before.st_size)
            if before.st_size != file.size or _digest(fd, cancel, file.size) != file.sha256 or _signature(before) != _signature(os.fstat(fd)):
                raise DownloadError("Existující soubor modelu nesouhlasí; nebyl přepsán.")
            return
        fd = _open_owned(dir_fd, part_name, os.O_RDWR | os.O_CREAT)
        before = os.fstat(fd)
        if before.st_size > file.size:
            raise DownloadError("Rozpracovaný soubor je větší než očekávaný model.")
        _transfer_with_retry(client, fd, file, cancel, report)
        report(file.name, 'verifying', file.size)
        before = os.fstat(fd)
        if before.st_size != file.size or _digest(fd, cancel, file.size) != file.sha256 or _signature(before) != _signature(os.fstat(fd)):
            raise DownloadError("Kontrolní součet staženého souboru nesouhlasí. Rozpracovaná část zůstala zachována; před novou přípravou ji můžete odstranit v části Začít přípravu souborů znovu.")
        current = os.stat(part_name, dir_fd=dir_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
            raise DownloadError("Rozpracovaný soubor se během kontroly změnil.")
        if cancel.is_set():
            raise DownloadCancelled()
        _publish_model(dir_fd, part_name, file.name)
    except (httpx.HTTPError, OSError) as error:
        if isinstance(error, OSError) and error.errno in _CAPACITY_ERRORS:
            raise DownloadError(_CAPACITY_MESSAGE) from None
        raise DownloadError("Stahování nebo zápis selhaly; rozpracovaný soubor zůstal zachován.") from None
    finally:
        if fd is not None:
            os.close(fd)
        os.close(dir_fd)


def import_one(directory: int, source_directory: Path, file: ModelFile, cancel: Event, report) -> None:
    """Resume a private partial from a pinned local file, then verify both copies."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,199}\.gguf', file.name):
        raise DownloadError('Neplatný název souboru modelu.')
    part_name = file.name + '.part'
    target_fd = source_fd = None
    try:
        _recover_old_publication(directory, file, cancel)
        try:
            target_fd = _open_owned(directory, file.name, os.O_RDONLY)
        except DownloadError:
            try:
                os.stat(file.name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise
        if target_fd is not None:
            before = os.fstat(target_fd)
            report(file.name, 'verifying', before.st_size)
            if before.st_size != file.size or _digest(target_fd, cancel, file.size) != file.sha256 or _signature(before) != _signature(os.fstat(target_fd)):
                raise DownloadError('Existující soubor modelu nesouhlasí; nebyl přepsán.')
            return

        source_fd = os.open(source_directory / file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        source_before = os.fstat(source_fd)
        if not stat.S_ISREG(source_before.st_mode) or source_before.st_size != file.size:
            raise DownloadError('Místní model není běžný soubor očekávané velikosti.')
        target_fd = _open_owned(directory, part_name, os.O_RDWR | os.O_CREAT)
        offset = os.fstat(target_fd).st_size
        if offset > file.size:
            raise DownloadError('Rozpracovaný soubor je větší než očekávaný model.')
        # Check an existing prefix before appending; it may come from a download.
        digest = sha256()
        position = 0
        while position < file.size:
            if cancel.is_set():
                raise DownloadCancelled()
            chunk = os.read(source_fd, min(BUFFER, file.size - position))
            if not chunk:
                raise DownloadError('Místní model se během kopírování změnil.')
            digest.update(chunk)
            prefix = min(len(chunk), max(0, offset - position))
            compared = 0
            while compared < prefix:
                existing = os.read(target_fd, prefix - compared)
                if not existing or existing != chunk[compared:compared + len(existing)]:
                    raise DownloadError('Rozpracovaný soubor neodpovídá místní kopii; odstraňte jej a zkuste to znovu.')
                compared += len(existing)
            remaining = memoryview(chunk)[prefix:]
            while remaining:
                count = os.write(target_fd, remaining)
                if count <= 0:
                    raise DownloadError('Kopii modelu nelze uložit.')
                remaining = remaining[count:]
            position += len(chunk)
            report(file.name, 'copying', position)
        os.fsync(target_fd)
        if digest.hexdigest() != file.sha256 or _signature(source_before) != _signature(os.fstat(source_fd)):
            raise DownloadError('Místní model se změnil nebo nesouhlasí jeho kontrolní součet.')
        report(file.name, 'verifying', position)
        before = os.fstat(target_fd)
        if before.st_size != file.size or _digest(target_fd, cancel, file.size) != file.sha256 or _signature(before) != _signature(os.fstat(target_fd)):
            raise DownloadError('Kontrolní součet kopie modelu nesouhlasí.')
        current = os.stat(part_name, dir_fd=directory, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
            raise DownloadError('Rozpracovaný soubor se během kontroly změnil.')
        if cancel.is_set():
            raise DownloadCancelled()
        _publish_model(directory, part_name, file.name)
    except OSError as error:
        if error.errno in _CAPACITY_ERRORS:
            raise DownloadError(_CAPACITY_MESSAGE) from None
        raise DownloadError('Místní model nelze přečíst nebo kopii uložit; rozpracovaný soubor zůstal zachován.') from None
    finally:
        if source_fd is not None:
            os.close(source_fd)
        if target_fd is not None:
            os.close(target_fd)


class DownloadManager:
    def __init__(self):
        self._guard = Lock()
        self._thread: Thread | None = None
        self._cancel = Event()
        self._state = 'idle'
        self._file: str | None = None
        self._bytes = 0
        self._error: str | None = None
        self._operation: str | None = None
        self._model: str | None = None
        self._agent_request: str | None = None

    def status(self):
        with self._guard:
            result = {'state': self._state, 'file': self._file, 'bytes': self._bytes, 'error': self._error,
                      'running': bool(self._thread and self._thread.is_alive()), 'external': False, 'operation': self._operation, 'model': self._model}
        if not result['running'] and _locked_by_other_instance():
            return {'state': 'external', 'file': None, 'bytes': 0, 'error': None, 'running': True, 'external': True, 'operation': None, 'model': None}
        return result

    def _report(self, name, phase, amount):
        with self._guard:
            self._file = name; self._state = phase; self._bytes = amount

    def agent_status(self):
        """Process-local observation; unknown after restart or a later operation."""
        with self._guard:
            return {'request_id':self._agent_request, 'state':self._state,
                    'running':bool(self._thread and self._thread.is_alive()),
                    'operation':self._operation, 'model':self._model}

    def start(self, operation: str = 'download', model_id: str = 'yue2-3b-q8_0', *, request_id: str | None = None) -> None:
        if operation not in ('download', 'import'):
            raise ValueError('Neznámá operace modelu.')
        if model_id not in MODEL_IDS:
            raise DownloadError('Neznámá varianta modelu.')
        files = FILES if model_id == 'yue2-3b-q8_0' else files_for_model(model_id)
        if not sys.platform.startswith('linux'):
            raise DownloadError('Správa stažených modelů je zatím dostupná pouze na Linuxu.')
        import fcntl
        with self._guard:
            if self._thread and self._thread.is_alive():
                raise DownloadError('Příprava modelů již probíhá.')
            try:
                root_fd = managed_directory_fd()
                lock_fd = _open_owned(root_fd, '.download.lock', os.O_RDWR | os.O_CREAT)
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    os.close(lock_fd)
                    raise DownloadError('Příprava modelů již probíhá v jiné instanci aplikace.') from None
                required = 0
                for item in files:
                    try:
                        os.stat(item.name, dir_fd=root_fd, follow_symlinks=False)
                    except FileNotFoundError:
                        pass
                    else:
                        continue
                    try:
                        info = os.stat(item.name + '.part', dir_fd=root_fd, follow_symlinks=False)
                        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                            or info.st_nlink != 1 or info.st_size > item.size):
                            raise DownloadError('Rozpracovaný soubor nemá bezpečnou podobu.')
                        required += item.size - info.st_size
                    except FileNotFoundError:
                        required += item.size
                disk = os.fstatvfs(root_fd)
                if disk.f_bavail * disk.f_frsize < required + RESERVE:
                    raise DownloadError('V úložišti není dost místa pro model a rezervu.')
            except Exception:
                if 'lock_fd' in locals():
                    try: os.close(lock_fd)
                    except OSError: pass
                if 'root_fd' in locals():
                    try: os.close(root_fd)
                    except OSError: pass
                raise
            self._cancel = Event()
            self._state = 'starting'; self._file = None; self._bytes = 0; self._error = None; self._operation = operation; self._model = model_id; self._agent_request = request_id
            self._thread = Thread(target=self._run, args=(root_fd, lock_fd, self._cancel, operation, files), daemon=True, name='newsrs-model-download')
            try:
                self._thread.start()
            except Exception:
                os.close(lock_fd); os.close(root_fd); self._thread = None; self._state = 'failed'
                raise

    def _run(self, root_fd: int, lock_fd: int, cancel: Event, operation: str, files) -> None:
        try:
            if operation == 'import':
                source = Path.home() / '.local/share/localhost-recording-studio/models/yue2-3b/gguf'
                for item in files:
                    import_one(root_fd, source, item, cancel, self._report)
            else:
                with httpx.Client(follow_redirects=False, timeout=httpx.Timeout(30, connect=10), trust_env=True) as client:
                    for item in files:
                        download_one(client, root_fd, item, cancel, self._report)
            with self._guard:
                self._state = 'complete'; self._file = None; self._bytes = 0
        except DownloadCancelled:
            with self._guard:
                self._state = 'cancelled'; self._file = None; self._bytes = 0
        except Exception as error:
            with self._guard:
                self._state = 'failed'; self._file = None; self._bytes = 0
                self._error = str(error) if isinstance(error, DownloadError) else 'Příprava modelu se nezdařila.'
        finally:
            os.close(lock_fd)
            os.close(root_fd)

    def cancel(self) -> bool:
        with self._guard:
            if not self._thread or not self._thread.is_alive():
                return False
            self._cancel.set()
            return True

    def cancel_agent(self, request_id: str, operation: str, model: str) -> bool:
        """Signal only the matching process-local transfer under the manager lock."""
        with self._guard:
            if (self._agent_request, self._operation, self._model) != (request_id, operation, model):
                return False
            if not self._thread or not self._thread.is_alive():
                return False
            self._cancel.set()
            return True

    def close(self) -> None:
        with self._guard:
            thread = self._thread
            self._cancel.set()
        if thread:
            thread.join(timeout=5)

    def clear_failure(self) -> None:
        with self._guard:
            if self._thread is None or not self._thread.is_alive():
                self._state = 'idle'; self._error = None; self._file = None; self._bytes = 0; self._model = None


if sys.platform == 'win32':
    from newsrs.windows_model_manager import WindowsDownloadManager
    manager = WindowsDownloadManager()
else:
    manager = DownloadManager()


def _locked_by_other_instance() -> bool:
    if not sys.platform.startswith('linux'):
        return False
    import fcntl
    path = default_database_path().parent / 'models' / 'yue2-gguf' / REVISION / '.download.lock'
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                return False
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False
        finally:
            os.close(fd)
    except OSError:
        return False


def discard_partials(model_id: str = 'yue2-3b-q8_0') -> int:
    """Explicitly discard only private partial files, never completed models."""
    if not sys.platform.startswith('linux'):
        raise DownloadError('Správa stažených modelů je zatím dostupná pouze na Linuxu.')
    if model_id not in MODEL_IDS:
        raise DownloadError('Neznámá varianta modelu.')
    files = FILES if model_id == 'yue2-3b-q8_0' else files_for_model(model_id)
    import fcntl
    root_fd = managed_directory_fd()
    lock_fd = None
    try:
        lock_fd = _open_owned(root_fd, '.download.lock', os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DownloadError('Nejprve zastavte stahování v druhé instanci.') from None
        entries = []
        for file in files:
            name = file.name + '.part'
            try:
                info = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise DownloadError('Rozpracovaný soubor nemá bezpečnou podobu.')
            entries.append((name, info.st_size))
        for name, _ in entries:
            os.unlink(name, dir_fd=root_fd)
        os.fsync(root_fd)
        return sum(size for _, size in entries)
    finally:
        if lock_fd is not None:
            os.close(lock_fd)
        os.close(root_fd)


def remove_managed_model(model_id: str, expected_identity: str) -> int:
    """Remove one confirmed managed variant, never its shared VAE or source."""
    if not sys.platform.startswith('linux') or model_id not in MODEL_IDS:
        raise DownloadError('Správa této varianty není dostupná.')
    import fcntl
    from newsrs.model_lifecycle import file_identity
    root_fd = managed_directory_fd()
    lock_fd = model_fd = None
    try:
        lock_fd = _open_owned(root_fd, '.download.lock', os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DownloadError('Nejprve zastavte přípravu modelu.') from None
        name = MODEL_IDS[model_id].name
        model_fd = _open_owned(root_fd, name, os.O_RDONLY)
        info = os.fstat(model_fd)
        try:
            current = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
        except OSError:
            raise DownloadError('Soubor se změnil. Obnovte stav modelů.') from None
        if file_identity(name, info) != expected_identity or file_identity(name, current) != expected_identity:
            raise DownloadError('Soubor se změnil. Obnovte stav modelů a potvrďte odstranění znovu.')
        os.unlink(name, dir_fd=root_fd)
        os.fsync(root_fd)
        return info.st_size
    finally:
        if model_fd is not None: os.close(model_fd)
        if lock_fd is not None: os.close(lock_fd)
        os.close(root_fd)
