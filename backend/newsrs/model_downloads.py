"""Explicit, resumable downloads of a small pinned model manifest."""
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import sys
from threading import Event, Lock, Thread
from urllib.parse import urljoin, urlsplit

import httpx

from newsrs.db import default_database_path
from newsrs.model_catalog import FILES, REPOSITORY, REVISION, ModelFile

BUFFER = 1024 * 1024
RESERVE = 128 * 1024 * 1024
ALLOWED_HOSTS = frozenset({"huggingface.co", "us.aws.cdn.hf.co", "eu.aws.cdn.hf.co", "cas-bridge.xethub.hf.co", "cdn-lfs.huggingface.co"})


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


def _digest(fd: int, cancel: Event) -> str:
    digest = sha256()
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        if cancel.is_set():
            raise DownloadCancelled()
        data = os.read(fd, BUFFER)
        if not data:
            break
        digest.update(data)
    return digest.hexdigest()


def _open_owned(dir_fd: int, name: str, flags: int) -> int:
    try:
        fd = os.open(name, flags | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    except OSError:
        raise DownloadError("Soubor modelu nelze bezpečně otevřít.") from None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        os.close(fd)
        raise DownloadError("Soubor modelu nemá bezpečná oprávnění.")
    return fd


def download_one(client: httpx.Client, directory: Path | int, file: ModelFile, cancel: Event, report) -> None:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,199}\.gguf', file.name):
        raise DownloadError("Neplatný název souboru modelu.")
    dir_fd = os.dup(directory) if isinstance(directory, int) else os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    part_name = file.name + '.part'
    fd = None
    try:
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
            if before.st_size != file.size or _digest(fd, cancel) != file.sha256 or _signature(before) != _signature(os.fstat(fd)):
                raise DownloadError("Existující soubor modelu nesouhlasí; nebyl přepsán.")
            return
        fd = _open_owned(dir_fd, part_name, os.O_RDWR | os.O_CREAT)
        before = os.fstat(fd)
        if before.st_size > file.size:
            raise DownloadError("Rozpracovaný soubor je větší než očekávaný model.")
        offset = before.st_size
        if offset < file.size:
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
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get('location')
                        if not location:
                            raise DownloadError("Stahování nelze přesměrovat.")
                        url = urljoin(url, location)
                        continue
                    if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                        raise DownloadError("Nečekané kódování odpovědi při stahování.")
                    if offset and response.status_code == 200:
                        # A server may ignore Range; restart this private partial file.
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
                    break
            else:
                raise DownloadError("Příliš mnoho přesměrování při stahování.")
        report(file.name, 'verifying', file.size)
        before = os.fstat(fd)
        if before.st_size != file.size or _digest(fd, cancel) != file.sha256 or _signature(before) != _signature(os.fstat(fd)):
            raise DownloadError("Kontrolní součet staženého souboru nesouhlasí.")
        current = os.stat(part_name, dir_fd=dir_fd, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != (before.st_dev, before.st_ino):
            raise DownloadError("Rozpracovaný soubor se během kontroly změnil.")
        try:
            os.link(part_name, file.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)
        except FileExistsError:
            raise DownloadError("Cílový soubor již existuje; nebyl přepsán.") from None
        os.unlink(part_name, dir_fd=dir_fd)
        os.fsync(dir_fd)
    except (httpx.HTTPError, OSError):
        raise DownloadError("Stahování nebo zápis selhaly; rozpracovaný soubor zůstal zachován.") from None
    finally:
        if fd is not None:
            os.close(fd)
        os.close(dir_fd)


class DownloadManager:
    def __init__(self):
        self._guard = Lock()
        self._thread: Thread | None = None
        self._cancel = Event()
        self._state = 'idle'
        self._file: str | None = None
        self._bytes = 0
        self._error: str | None = None

    def status(self):
        with self._guard:
            result = {'state': self._state, 'file': self._file, 'bytes': self._bytes, 'error': self._error,
                      'running': bool(self._thread and self._thread.is_alive()), 'external': False}
        if not result['running'] and _locked_by_other_instance():
            return {'state': 'external', 'file': None, 'bytes': 0, 'error': None, 'running': True, 'external': True}
        return result

    def _report(self, name, phase, amount):
        with self._guard:
            self._file = name; self._state = phase; self._bytes = amount

    def start(self) -> None:
        if not sys.platform.startswith('linux'):
            raise DownloadError('Správa stažených modelů je zatím dostupná pouze na Linuxu.')
        import fcntl
        with self._guard:
            if self._thread and self._thread.is_alive():
                raise DownloadError('Stahování již probíhá.')
            try:
                root_fd = managed_directory_fd()
                lock_fd = _open_owned(root_fd, '.download.lock', os.O_RDWR | os.O_CREAT)
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    os.close(lock_fd)
                    raise DownloadError('Stahování již probíhá v jiné instanci aplikace.') from None
                required = 0
                for item in FILES:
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
            self._state = 'starting'; self._file = None; self._bytes = 0; self._error = None
            self._thread = Thread(target=self._run, args=(root_fd, lock_fd, self._cancel), daemon=True, name='newsrs-model-download')
            try:
                self._thread.start()
            except Exception:
                os.close(lock_fd); os.close(root_fd); self._thread = None; self._state = 'failed'
                raise

    def _run(self, root_fd: int, lock_fd: int, cancel: Event) -> None:
        try:
            with httpx.Client(follow_redirects=False, timeout=httpx.Timeout(30, connect=10), trust_env=True) as client:
                for item in FILES:
                    download_one(client, root_fd, item, cancel, self._report)
            with self._guard:
                self._state = 'complete'; self._file = None; self._bytes = 0
        except DownloadCancelled:
            with self._guard:
                self._state = 'cancelled'; self._file = None; self._bytes = 0
        except Exception as error:
            with self._guard:
                self._state = 'failed'; self._file = None; self._bytes = 0
                self._error = str(error) if isinstance(error, DownloadError) else 'Stažení modelu se nezdařilo.'
        finally:
            os.close(lock_fd)
            os.close(root_fd)

    def cancel(self) -> bool:
        with self._guard:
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
                self._state = 'idle'; self._error = None; self._file = None; self._bytes = 0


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


def discard_partials() -> int:
    """Explicitly discard only private partial files, never completed models."""
    if not sys.platform.startswith('linux'):
        raise DownloadError('Správa stažených modelů je zatím dostupná pouze na Linuxu.')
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
        for file in FILES:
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
