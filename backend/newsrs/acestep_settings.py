"""Machine-local ACE-Step checkout setting, intentionally outside backups."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import tempfile
from uuid import UUID, uuid4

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


def _read(directory, *, with_change_id=False):
    try: fd=os.open(NAME,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
    except FileNotFoundError:return (None,None,None,None) if with_change_id else (None,None)
    try:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077
                or info.st_nlink!=1 or info.st_size>8192):raise SettingsError('Uložené nastavení není bezpečné.')
        raw=os.read(fd,8193)
        if len(raw)>8192:raise SettingsError('Uložené nastavení je příliš velké.')
        try: value=json.loads(raw)
        except (ValueError,UnicodeError):raise SettingsError('Uložené nastavení není platné.') from None
        if not isinstance(value,dict) or type(value.get('version')) is not int:
            raise SettingsError('Uložené nastavení není platné.')
        change_id=None;previous_token=None
        if value['version']==1 and set(value)=={'version','root'}:
            path=clean_path(value['root'])
        elif value['version']==2 and set(value)=={'version','root','change_id'}:
            try:
                change_id=value['change_id']
                if not isinstance(change_id,str) or str(UUID(change_id))!=change_id: raise ValueError
            except (ValueError,TypeError,AttributeError):
                raise SettingsError('Uložené nastavení není platné.') from None
            path=clean_path(value['root']) if value['root'] is not None else None
            change_id=None  # Version 2 did not record the request precondition.
        elif value['version']==3 and set(value)=={'version','root','change_id','previous_token'}:
            try:
                change_id=value['change_id'];previous_token=value['previous_token']
                if not isinstance(change_id,str) or str(UUID(change_id))!=change_id:raise ValueError
                if previous_token is not None and (not isinstance(previous_token,str) or len(previous_token)!=64 or any(c not in '0123456789abcdef' for c in previous_token)):raise ValueError
            except (ValueError,TypeError,AttributeError):raise SettingsError('Uložené nastavení není platné.') from None
            path=clean_path(value['root']) if value['root'] is not None else None
        else:
            raise SettingsError('Uložené nastavení není platné.')
        token=sha256(raw).hexdigest()
        return (path,token,change_id,previous_token) if with_change_id else (path,token)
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


def save(value,expected_token, *, change_id=None):
    """Compare and replace the local setting.

    An optional change ID recognizes a retry only while that change remains
    current. Long-term UUID uniqueness and outcome tracking require a durable
    request ledger; this function deliberately does not provide either.
    """
    path=clean_path(value) if value is not None else None
    if expected_token is not None and (not isinstance(expected_token,str) or len(expected_token)!=64 or any(c not in '0123456789abcdef' for c in expected_token)):
        raise SettingsError('Identita nastavení není platná.')
    if change_id is not None:
        try:
            if not isinstance(change_id,str) or str(UUID(change_id))!=change_id:raise ValueError
        except (ValueError,TypeError,AttributeError):raise SettingsError('Identifikátor změny není platný.') from None
    with locked() as (root,directory):
        return _save_locked(root,directory,path,expected_token,change_id)


def _save_locked(root,directory,path,expected_token,change_id):
    previous,token,previous_id,prior_token=_read(directory,with_change_id=True)
    if change_id is not None and previous_id==change_id:
        if previous!=path or prior_token!=expected_token:raise SettingsError('Identifikátor patří jiné změně.')
        os.fsync(directory)
        return previous,token
    if token!=expected_token:raise SettingsError('Nastavení se změnilo. Obnovte je a zkontrolujte cestu.')
    # Keep a path-free tombstone when clearing the setting. A fresh identity
    # prevents an old request becoming valid again after any intervening edit.
    payload={'version':3,'root':path,'change_id':change_id,'previous_token':expected_token} if change_id else {'version':2,'root':path,'change_id':str(uuid4())}
    raw=(json.dumps(payload,ensure_ascii=False,separators=(',',':'))+'\n').encode()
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
