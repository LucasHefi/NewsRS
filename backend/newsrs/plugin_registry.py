"""Explicit local registration of pinned text plugins; no code is installed.

The registry belongs to the active data directory and is intentionally not
part of a backup. Registered files stay where their owner put them. This is
not a security boundary against processes running as the same user.
"""
from contextlib import contextmanager, nullcontext
import json
import os
import re
import stat
import sys
import tempfile
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from newsrs.db import default_database_path

router = APIRouter(prefix='/api/v1/text-plugin-registry', tags=['plugins'])
REGISTRY = '.newsrs-text-plugins.json'
LOCK = '.newsrs-text-plugins.lock'
MAX_BYTES = 65536
MAX_ITEMS = 8


class RegistryError(ValueError):
    pass


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def _valid_path(value):
    return (isinstance(value, str) and 0 < len(value) <= 4096 and os.path.isabs(value)
            and not any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value))


def _root():
    return default_database_path().parent.absolute()


def _private_root(root):
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RegistryError('Datová složka pro seznam pluginů není soukromá.')


@contextmanager
def _locked(root):
    if not sys.platform.startswith('linux'):
        raise RegistryError('Správa pluginů je zatím dostupná pouze na Linuxu.')
    import fcntl
    _private_root(root)
    parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                raise RegistryError('Zámek seznamu pluginů není bezpečný.')
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RegistryError('Jiné okno právě mění seznam pluginů. Obnovte seznam.') from None
            try:
                yield parent
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def _unique_pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _read_at(parent):
    from newsrs.plugin_host import SHA256
    try:
        fd = os.open(REGISTRY, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:
        return {'revision': None, 'plugins': []}
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_nlink != 1 or info.st_size > MAX_BYTES):
            raise RegistryError('Seznam pluginů není bezpečný.')
        raw = os.read(fd, MAX_BYTES + 1)
        if len(raw) != info.st_size:
            raise RegistryError('Seznam pluginů nelze spolehlivě načíst.')
        try:
            value = json.loads(raw, object_pairs_hook=_unique_pairs)
            if (not isinstance(value, dict) or set(value) != {'version', 'revision', 'plugins'}
                    or type(value['version']) is not int or value['version'] != 1
                    or not _uuid(value['revision']) or not isinstance(value['plugins'], list)
                    or len(value['plugins']) > MAX_ITEMS):
                raise ValueError
            ids = set()
            for item in value['plugins']:
                if (not isinstance(item, dict) or set(item) not in ({'path', 'plugin_id', 'version', 'manifest_sha256'}, {'path', 'plugin_id', 'version', 'manifest_sha256', 'enabled'})
                        or ('enabled' in item and type(item['enabled']) is not bool)
                        or not _valid_path(item['path']) or not isinstance(item['plugin_id'], str)
                        or not isinstance(item['version'], str) or not isinstance(item['manifest_sha256'], str)
                        or not SHA256.fullmatch(item['manifest_sha256'])):
                    raise ValueError
                if (not re.fullmatch(r'[a-z][a-z0-9-]{1,62}', item['plugin_id'], re.ASCII)
                        or len(item['version']) > 64 or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', item['version'], re.ASCII)
                        or item['plugin_id'] in ids):
                    raise ValueError
                ids.add(item['plugin_id'])
        except (ValueError, UnicodeError, RecursionError, TypeError):
            raise RegistryError('Seznam pluginů je poškozený.') from None
        return {'revision': value['revision'], 'plugins': value['plugins']}
    finally:
        os.close(fd)


def read_registry():
    root = _root()
    if not sys.platform.startswith('linux'):
        return {'revision': None, 'plugins': []}
    if not os.path.lexists(root / REGISTRY):
        return {'revision': None, 'plugins': []}
    try:
        _private_root(root)
        parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            return _read_at(parent)
        finally:
            os.close(parent)
    except OSError as error:
        raise RegistryError('Seznam pluginů nelze načíst.') from error


def _write(root, state):
    payload = json.dumps({'version': 1, **state}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if len(payload) > MAX_BYTES:
        raise RegistryError('Seznam pluginů je příliš velký.')
    fd, name = tempfile.mkstemp(prefix='.newsrs-plugins-', dir=root)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(payload); output.flush(); os.fsync(output.fileno())
        os.replace(name, root / REGISTRY)
        parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def inspect(path):
    from newsrs.plugin_host import _configured_at
    if not sys.platform.startswith('linux') or not _valid_path(path):
        raise RegistryError('Zadejte úplnou cestu k manifestu místního pluginu.')
    try:
        manifest, digest, provider = _configured_at(path)
        if (not re.fullmatch(r'[a-z][a-z0-9-]{1,62}', manifest.plugin_id, re.ASCII)
                or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', manifest.version, re.ASCII)):
            raise ValueError('noncanonical identity')
        return manifest, digest, provider
    except (OSError, ValueError, AttributeError, TypeError):
        raise RegistryError('Plugin nelze načíst nebo jeho soubory neprošly kontrolou.') from None


def managed_plugins(state=None):
    """Return valid entries and invalid identities without running code."""
    state = state if state is not None else read_registry()
    valid, invalid = [], []
    for item in state['plugins']:
        try:
            manifest, digest, provider = inspect(item['path'])
            if (manifest.plugin_id, manifest.version, digest) != (item['plugin_id'], item['version'], item['manifest_sha256']):
                raise RegistryError('changed')
            if item.get('enabled', True):
                valid.append((manifest, digest, provider))
        except RegistryError:
            invalid.append(item['plugin_id'])
    return valid, invalid


def change(operation, data, *, request_id=None, locked_parent=None):
    from newsrs.plugin_host import _environment_plugins
    root = _root()
    if request_id is not None and (not _uuid(request_id) or request_id == data.expected_revision):
        raise RegistryError('Identifikátor změny seznamu není platný.')
    try:
        with (_locked(root) if locked_parent is None else nullcontext(locked_parent)) as parent:
            state = _read_at(parent)
            if state['revision'] != data.expected_revision:
                raise RegistryError('Seznam pluginů mezitím změnilo jiné okno. Obnovte jej.')
            if operation in ('add', 'update'):
                manifest, digest, _ = inspect(data.path)
                if (manifest.plugin_id, manifest.version, digest) != (data.plugin_id, data.version, data.manifest_sha256):
                    raise RegistryError('Plugin se změnil. Zkontrolujte jej a potvrďte znovu.')
                entry = {'path': data.path, 'plugin_id': manifest.plugin_id,
                         'version': manifest.version, 'manifest_sha256': digest}
                if operation == 'add':
                    environment = _environment_plugins()
                    if len(environment) + len(state['plugins']) >= MAX_ITEMS:
                        raise RegistryError('Je dosažen limit osmi pluginů.')
                    if manifest.plugin_id in [m.plugin_id for m, _, _ in environment] + [item['plugin_id'] for item in state['plugins']]:
                        raise RegistryError('Plugin se stejnou identitou je již v seznamu.')
                    state['plugins'].append(entry)
                else:
                    index = next((i for i, item in enumerate(state['plugins']) if item['plugin_id'] == manifest.plugin_id), None)
                    if index is None:
                        raise RegistryError('Plugin již v seznamu není. Obnovte seznam.')
                    entry['enabled'] = state['plugins'][index].get('enabled', True)
                    state['plugins'][index] = entry
            elif operation == 'set_enabled':
                entry = next((item for item in state['plugins'] if item['plugin_id'] == data.plugin_id), None)
                if entry is None:
                    raise RegistryError('Plugin již v seznamu není. Obnovte seznam.')
                if data.enabled:
                    manifest, digest, _ = inspect(entry['path'])
                    if (manifest.plugin_id, manifest.version, digest) != (entry['plugin_id'], entry['version'], entry['manifest_sha256']):
                        raise RegistryError('Plugin se změnil. Nejprve zkontrolujte a potvrďte jeho aktualizaci.')
                entry['enabled'] = data.enabled
            elif operation == 'remove':
                before = len(state['plugins'])
                state['plugins'] = [item for item in state['plugins'] if item['plugin_id'] != data.plugin_id]
                if len(state['plugins']) == before:
                    raise RegistryError('Plugin již v seznamu není. Obnovte seznam.')
            else:
                raise RegistryError('Neznámá změna seznamu pluginů.')
            state['revision'] = request_id if request_id is not None else str(uuid4())
            _write(root, state)
        return state
    except RegistryError:
        raise
    except (OSError, ValueError) as error:
        raise RegistryError('Změnu seznamu nelze potvrdit. Před dalším pokusem obnovte seznam.') from error


class InspectInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    path: str = Field(min_length=1, max_length=4096)


class AddInput(InspectInput):
    plugin_id: str = Field(min_length=2, max_length=63, pattern=r'^[a-z][a-z0-9-]*$')
    version: str = Field(min_length=5, max_length=64, pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$')
    manifest_sha256: str = Field(min_length=64, max_length=64, pattern=r'^[a-f0-9]{64}$')
    expected_revision: str | None
    confirmed: bool

    @field_validator('expected_revision')
    @classmethod
    def valid_revision(cls, value):
        if value is not None and not _uuid(value): raise ValueError('Neplatná verze seznamu.')
        return value

    @field_validator('confirmed')
    @classmethod
    def must_confirm(cls, value):
        if value is not True: raise ValueError('Přidání pluginu je nutné potvrdit.')
        return value


class RemoveInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    plugin_id: str = Field(min_length=2, max_length=63, pattern=r'^[a-z][a-z0-9-]*$')
    expected_revision: str | None
    confirmed: bool
    _revision = field_validator('expected_revision')(AddInput.valid_revision.__func__)
    _confirmed = field_validator('confirmed')(AddInput.must_confirm.__func__)


class EnableInput(RemoveInput):
    enabled: bool


def _info(manifest, digest):
    return {'plugin_id': manifest.plugin_id, 'version': manifest.version, 'manifest_sha256': digest,
            'entrypoint_sha256': manifest.entrypoint_sha256, 'permissions': manifest.permissions}


@router.get('')
def registry(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        state = read_registry()
        _, invalid = managed_plugins(state)
        return {'supported': sys.platform.startswith('linux'), 'revision': state['revision'],
                'plugins': [{**item, 'enabled': item.get('enabled', True), 'available': item['plugin_id'] not in invalid} for item in state['plugins']]}
    except RegistryError as error:
        raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None


@router.post('/inspect')
def inspect_endpoint(data: InspectInput, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        manifest, digest, _ = inspect(data.path)
        return _info(manifest, digest)
    except RegistryError as error:
        raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None


@router.post('/add')
def add(data: AddInput, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        change('add', data)
        return registry(response)
    except RegistryError as error:
        raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None


@router.post('/update')
def update(data: AddInput, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        change('update', data)
        return registry(response)
    except RegistryError as error:
        raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None


@router.post('/remove')
def remove(data: RemoveInput, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        change('remove', data)
        return registry(response)
    except RegistryError as error:
        raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None


@router.post('/set-enabled')
def set_enabled(data: EnableInput, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        change('set_enabled', data)
        return registry(response)
    except RegistryError as error:
        raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None
