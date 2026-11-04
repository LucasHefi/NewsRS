"""Machine-local ACE-Step checkout setting, intentionally outside backups."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile

try:
    import fcntl
except ImportError:
    fcntl = None

from newsrs.db import default_database_path

NAME = 'acestep-runtime.json'
LOCK = '.acestep-runtime.lock'


class SettingsError(Exception):
    pass


def clean_path(value):
    if (not isinstance(value,str) or not value or len(value)>4096 or not Path(value).is_absolute()
            or any(ord(c)<32 or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise SettingsError('Zadejte platnou absolutní cestu k připravenému prostředí.')
    if len(value.encode('utf-8')) > 4096:
        raise SettingsError('Cesta k prostředí je příliš dlouhá.')
    return value


@contextmanager
def locked():
    if fcntl is None: raise SettingsError('Nastavení ACE-Step není na tomto systému dostupné.')
    root=default_database_path().parent
    try:
        directory=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    except OSError: raise SettingsError('Datová složka není dostupná.') from None
    lock=None
    try:
        info=os.fstat(directory)
        if info.st_uid!=os.getuid() or info.st_mode & 0o077: raise SettingsError('Datová složka není soukromá.')
        lock=os.open(LOCK,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=directory)
        info=os.fstat(lock)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink!=1:
            raise SettingsError('Zámek nastavení není bezpečný.')
        fcntl.flock(lock,fcntl.LOCK_EX)
        yield root,directory
    except OSError:
        raise SettingsError('Nastavení ACE-Step není dostupné.') from None
    finally:
        if lock is not None:os.close(lock)
        os.close(directory)


def _read(directory):
    try: fd=os.open(NAME,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
    except FileNotFoundError:return None,None
    try:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077
                or info.st_nlink!=1 or info.st_size>8192):raise SettingsError('Uložené nastavení není bezpečné.')
        raw=os.read(fd,8193)
        if len(raw)>8192:raise SettingsError('Uložené nastavení je příliš velké.')
        try: value=json.loads(raw)
        except (ValueError,UnicodeError):raise SettingsError('Uložené nastavení není platné.') from None
        if not isinstance(value,dict) or set(value)!={'version','root'} or type(value['version']) is not int or value['version']!=1:
            raise SettingsError('Uložené nastavení není platné.')
        return clean_path(value['root']),sha256(raw).hexdigest()
    finally:os.close(fd)


def read():
    if fcntl is None or not hasattr(os, 'O_DIRECTORY') or not hasattr(os, 'getuid'):
        raise SettingsError('Nastavení ACE-Step není na tomto systému dostupné.')
    try:
        directory=os.open(default_database_path().parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            info=os.fstat(directory)
            if info.st_uid!=os.getuid() or info.st_mode & 0o077:raise SettingsError('Datová složka není soukromá.')
            return _read(directory)
        finally:os.close(directory)
    except OSError:
        raise SettingsError('Nastavení ACE-Step není dostupné.') from None


def save(value,expected_token):
    path=clean_path(value) if value is not None else None
    if expected_token is not None and (not isinstance(expected_token,str) or len(expected_token)!=64):
        raise SettingsError('Identita nastavení není platná.')
    with locked() as (root,directory):
        _previous,token=_read(directory)
        if token!=expected_token:raise SettingsError('Nastavení se změnilo. Obnovte je a zkontrolujte cestu.')
        if path is None:
            if token is not None:os.unlink(NAME,dir_fd=directory);os.fsync(directory)
            return None,None
        raw=(json.dumps({'version':1,'root':path},ensure_ascii=False,separators=(',',':'))+'\n').encode()
        fd,name=tempfile.mkstemp(prefix='.acestep-runtime-',dir=root)
        try:
            with os.fdopen(fd,'wb') as output:
                output.write(raw);output.flush();os.fsync(output.fileno())
            os.replace(name,NAME,dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:os.unlink(name)
            except FileNotFoundError:pass
        return path,sha256(raw).hexdigest()
