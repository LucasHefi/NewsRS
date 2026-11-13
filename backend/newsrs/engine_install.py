"""Install the already local, pinned Linux YuE2 engine without overwriting it."""
import ctypes
from contextlib import nullcontext
import errno
from hashlib import sha256
import os
from pathlib import Path
import stat
import sys
import time
from threading import Lock
from uuid import uuid4

from newsrs.db import default_database_path
from newsrs.model_catalog import ENGINE_REVISION
from newsrs import music_runtime
from newsrs.yue_worker import LIBRARIES

FILES = ('yue-synth', *LIBRARIES)
MAX_FILE = 512 * 1024**2
RESERVE = 128 * 1024**2
_lock = Lock()


class EngineInstallError(Exception):
    pass


def _directory(fd):
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise EngineInstallError('Úložiště enginu není soukromé nebo dostupné.')


def _open_parent(create):
    fd = None
    try:
        fd = os.open(default_database_path().parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        _directory(fd)
        for component in ('engines', 'yue2.cpp'):
            if create:
                try: os.mkdir(component, 0o700, dir_fd=fd)
                except FileExistsError: pass
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            try: _directory(child)
            except Exception: os.close(child); raise
            os.close(fd); fd = child
        return fd
    except FileNotFoundError:
        if fd is not None: os.close(fd)
        if not create: return None
        raise EngineInstallError('Úložiště enginu není dostupné.') from None
    except OSError:
        if fd is not None: os.close(fd)
        raise EngineInstallError('Úložiště enginu nelze bezpečně otevřít.') from None
    except Exception:
        if fd is not None: os.close(fd)
        raise


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _open_sources():
    root = music_runtime.studio_engine_dir().resolve(strict=True)
    if not root.is_dir(): raise EngineInstallError('Místní engine nebyl nalezen.')
    handles = {}
    try:
        for name in FILES:
            target = (root / name).resolve(strict=True)
            if not target.is_relative_to(root): raise EngineInstallError('Soubor enginu je mimo původní složku.')
            fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            handles[name] = fd
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_FILE:
                raise EngineInstallError('Soubor enginu není podporovaný.')
            if name == 'yue-synth' and not info.st_mode & 0o111:
                raise EngineInstallError('Engine není spustitelný.')
        return handles
    except Exception:
        for fd in handles.values(): os.close(fd)
        raise


def _copy_verified(source, target_dir, name):
    before = os.fstat(source)
    if not 0 < before.st_size <= MAX_FILE:
        raise EngineInstallError('Soubor enginu není podporovaný.')
    output = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o700 if name == 'yue-synth' else 0o600, dir_fd=target_dir)
    try:
        os.fchmod(output, 0o700 if name == 'yue-synth' else 0o600)
        digest = sha256(); copied = 0
        os.lseek(source, 0, os.SEEK_SET)
        while True:
            data = os.read(source, 1024 * 1024)
            if not data: break
            copied += len(data)
            if copied > before.st_size or copied > MAX_FILE:
                raise EngineInstallError('Soubor enginu se při kopírování změnil.')
            digest.update(data)
            view = memoryview(data)
            while view:
                count = os.write(output, view)
                if count <= 0: raise EngineInstallError('Soubor enginu nelze uložit.')
                view = view[count:]
        if copied != before.st_size or _signature(before) != _signature(os.fstat(source)) or digest.hexdigest() != music_runtime.LOCAL_HASHES[name]:
            raise EngineInstallError('Kontrolní součet zdrojového enginu nesouhlasí nebo se soubor změnil.')
        os.fsync(output)
    finally:
        os.close(output)


def _verify_directory(fd):
    _directory(fd)
    try:
        for name in FILES:
            file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            try:
                before = os.fstat(file_fd)
                if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_mode & 0o077
                    or before.st_nlink != 1 or not 0 < before.st_size <= MAX_FILE
                    or (name == 'yue-synth' and not before.st_mode & 0o100)):
                    raise EngineInstallError('Kopie enginu není bezpečná.')
                digest = sha256(); remaining = before.st_size
                while remaining:
                    chunk = os.read(file_fd, min(1024 * 1024, remaining))
                    if not chunk: raise EngineInstallError('Kopie enginu je neúplná.')
                    digest.update(chunk); remaining -= len(chunk)
                if os.read(file_fd, 1): raise EngineInstallError('Kopie enginu se změnila.')
                if _signature(before) != _signature(os.fstat(file_fd)) or digest.hexdigest() != music_runtime.LOCAL_HASHES[name]:
                    raise EngineInstallError('Kontrolní součet kopie enginu nesouhlasí.')
            finally:
                os.close(file_fd)
    except OSError:
        raise EngineInstallError('Kopie enginu není úplná nebo dostupná.') from None


def _check_installed(parent):
    try:
        fd = os.open(ENGINE_REVISION, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except FileNotFoundError:
        return False
    except OSError:
        raise EngineInstallError('Existující kopii enginu nelze bezpečně otevřít.') from None
    try:
        _verify_directory(fd)
        return True
    finally:
        os.close(fd)


def _publish(parent, temporary):
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
    except (AttributeError, OSError):
        raise EngineInstallError('Tento systém nepodporuje bezpečné uložení enginu.') from None
    if rename(parent, os.fsencode(temporary), parent, os.fsencode(ENGINE_REVISION), 1) != 0:
        if ctypes.get_errno() in (errno.EEXIST, errno.ENOTEMPTY):
            return False
        raise EngineInstallError('Engine nelze bezpečně zveřejnit.')
    return True


def import_local_engine(*,expected_source_identity=None,expected_source_bytes=None,deadline=None,publish_guard=None):
    if not sys.platform.startswith('linux'):
        raise EngineInstallError('Převzetí enginu je dostupné jen na Linuxu.')
    if not _lock.acquire(blocking=False):
        raise EngineInstallError('Jiné převzetí enginu již probíhá.')
    parent = None; stage = None; stage_fd = None; sources = {}; created = []
    try:
        guarded=expected_source_identity is not None or expected_source_bytes is not None
        if guarded:
            import re
            if (not isinstance(expected_source_identity,str) or not re.fullmatch(r'[0-9a-f]{64}',expected_source_identity)
                    or type(expected_source_bytes) is not int or not 1<=expected_source_bytes<=2**53-1):
                raise EngineInstallError('Neplatná identita zdrojového enginu.')
        if deadline is not None and time.time()>=deadline:raise EngineInstallError('Platnost žádosti vypršela.')
        parent = _open_parent(True)
        if _check_installed(parent):
            if guarded:raise EngineInstallError('Cílový engine se změnil; obnovte stav.')
            return {'created': False}
        try: sources = _open_sources()
        except OSError: raise EngineInstallError('Místní soubory enginu nebyly nalezeny.') from None
        needed = sum(os.fstat(fd).st_size for fd in sources.values())
        if guarded:
            from newsrs.agent_engine_import_context import identity
            if identity(sources)!=(expected_source_identity,expected_source_bytes):
                raise EngineInstallError('Zdrojový engine se změnil; obnovte stav.')
        volume = os.fstatvfs(parent)
        if volume.f_bavail * volume.f_frsize < needed + RESERVE:
            raise EngineInstallError('Pro kopii enginu a rezervu není dost místa.')
        stage = '.import-' + uuid4().hex
        os.mkdir(stage, 0o700, dir_fd=parent)
        stage_fd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        _directory(stage_fd)
        for name, source in sources.items():
            # A failed copy may already have created the target.
            created.append(name)
            _copy_verified(source, stage_fd, name)
        _verify_directory(stage_fd)
        os.fsync(stage_fd)
        with publish_guard() if publish_guard is not None else nullcontext():
            if deadline is not None and time.time()>=deadline:raise EngineInstallError('Platnost žádosti vypršela.')
            if not _publish(parent, stage):
                if guarded:raise EngineInstallError('Cílový engine se změnil; obnovte stav.')
                if not _check_installed(parent): raise EngineInstallError('Cílová kopie enginu zmizela.')
                return {'created': False}
            stage = None  # Publication succeeded; never remove it if the directory sync fails.
            os.fsync(parent)
        return {'created': True}
    except OSError:
        raise EngineInstallError('Kopírování enginu se nezdařilo.') from None
    finally:
        for fd in sources.values(): os.close(fd)
        if stage is not None and stage_fd is not None:
            for name in created:
                try: os.unlink(name, dir_fd=stage_fd)
                except OSError: pass
            os.close(stage_fd); stage_fd = None
            try: os.rmdir(stage, dir_fd=parent)
            except OSError: pass
        if stage_fd is not None: os.close(stage_fd)
        if parent is not None: os.close(parent)
        _lock.release()
