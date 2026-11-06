"""Local backup creation, download, and isolated restore without overwrites."""
import asyncio
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
from threading import Lock, Thread
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from newsrs.backup_bundle import BackupError, create_backup, restore_backup
from newsrs import backup_verify_cleanup as cleanup
from newsrs.db import default_database_path
from newsrs.dataset_selection import DatasetSelectionError, select_dataset, selection_state

router = APIRouter(prefix='/api/v1/backups', tags=['backups'])
MAX_UPLOAD = 100 * 1024**3
BUFFER = 1024 * 1024


def _directory(name: str) -> Path:
    if sys.platform == 'win32':
        if name not in ('backups', 'backup-incoming', 'restores'):
            raise BackupError('Obnova a kontrola záloh nejsou na Windows zatím dostupné.')
        from newsrs.windows_files import create_private_directory, hold_directory_tree, require_private_directory_acl
        root = default_database_path().parent.absolute()
        target = root / name
        try:
            with hold_directory_tree(Path(root.anchor), root):
                try:
                    create_private_directory(target)
                except FileExistsError:
                    pass
                with hold_directory_tree(root, target):
                    require_private_directory_acl(target)
        except OSError:
            raise BackupError('Složku záloh nelze bezpečně otevřít.') from None
        return target
    if not sys.platform.startswith('linux'):
        raise BackupError('Zálohování je v tomto sestavení zatím ověřené pouze na Linuxu.')
    root = default_database_path().parent
    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            root_info = os.fstat(root_fd)
            if root_info.st_uid != os.getuid() or root_info.st_mode & 0o077:
                raise BackupError('Datová složka aplikace není soukromá.')
            try:
                os.mkdir(name, 0o700, dir_fd=root_fd)
            except FileExistsError:
                pass
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            try:
                info = os.fstat(fd)
                if info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise BackupError('Složka záloh není soukromá.')
            finally:
                os.close(fd)
        finally:
            os.close(root_fd)
    except OSError:
        raise BackupError('Složku záloh nelze bezpečně otevřít.') from None
    return root / name


def _id(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except (AttributeError, TypeError, ValueError):
        return False


class BackupManager:
    def __init__(self):
        self.lock = Lock()
        self.thread: Thread | None = None
        self.state = 'idle'
        self.last_id = None
        self.error = None

    def status(self):
        with self.lock:
            return {'state': self.state, 'backup_id': self.last_id, 'error': self.error,
                    'running': bool(self.thread and self.thread.is_alive())}

    def start(self) -> str:
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise BackupError('Záloha se již vytváří.')
            directory = _directory('backups')
            identifier = str(uuid4())
            self.state = 'running'; self.last_id = identifier; self.error = None
            self.thread = Thread(target=self._run, args=(directory, identifier), name='newsrs-backup', daemon=True)
            try:
                self.thread.start()
            except Exception:
                self.thread = None; self.state = 'failed'; self.last_id = None
                raise BackupError('Zálohování nelze spustit.') from None
            return identifier

    def _run(self, directory, identifier):
        try:
            if sys.platform == 'win32':
                from newsrs.windows_files import hold_directory_tree, require_private_directory_acl
                with hold_directory_tree(Path(directory.anchor), directory):
                    require_private_directory_acl(directory)
                    create_backup(default_database_path().parent, directory / f'{identifier}.zip')
            else:
                create_backup(default_database_path().parent, directory / f'{identifier}.zip')
            with self.lock: self.state = 'complete'
        except Exception as error:
            with self.lock:
                self.state = 'failed'
                self.error = str(error) if isinstance(error, BackupError) else 'Zálohu nelze vytvořit.'


manager = BackupManager()


class VerificationManager:
    """One explicit test restore at a time; never publish it as user data."""
    def __init__(self):
        self.lock=Lock(); self.thread=None; self.state='idle'; self.backup_id=None; self.error=None; self.result=None

    def status(self):
        with self.lock:
            return {'state':self.state,'backup_id':self.backup_id,'error':self.error,'result':self.result,
                    'running':bool(self.thread and self.thread.is_alive())}

    def start(self, identifier):
        if not _id(identifier): raise BackupError('Záloha nebyla nalezena.')
        with self.lock:
            if self.thread and self.thread.is_alive(): raise BackupError('Kontrola zálohy již probíhá.')
            directory=_directory('backups'); parent=fd=None
            if sys.platform == 'win32':
                from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
                try:
                    with hold_directory_tree(Path(directory.anchor), directory):
                        require_private_directory_acl(directory)
                        fd = open_existing_regular_file(directory / f'{identifier}.zip')
                        os.close(fd); fd = None
                    self.state='running'; self.backup_id=identifier; self.error=None; self.result=None
                    self.thread=Thread(target=self._run_windows,args=(directory,identifier),name='newsrs-backup-verification',daemon=True)
                    self.thread.start()
                except (OSError, RuntimeError):
                    if fd is not None: os.close(fd)
                    self.thread=None; self.state='failed'; self.backup_id=identifier; self.result=None
                    self.error='Kontrolu zálohy nelze spustit.'
                    raise BackupError(self.error) from None
                return
            try:
                parent=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                fd=os.open(f'{identifier}.zip',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink!=1:
                    raise BackupError('Zálohu nelze bezpečně otevřít.')
                self.state='running';self.backup_id=identifier;self.error=None;self.result=None
                self.thread=Thread(target=self._run,args=(directory,identifier,parent,fd,info),name='newsrs-backup-verification',daemon=True)
                self.thread.start(); parent=fd=None
            except (OSError, RuntimeError):
                self.thread=None;self.state='failed';self.backup_id=identifier;self.result=None;self.error='Kontrolu zálohy nelze spustit.'
                raise BackupError(self.error) from None
            finally:
                if fd is not None: os.close(fd)
                if parent is not None: os.close(parent)

    def _run(self,directory,identifier,parent,fd,before):
        try:
            with cleanup.operation_lock(directory):
                with tempfile.TemporaryDirectory(prefix='.newsrs-verify-',dir=directory) as temporary:
                    cleanup.mark(Path(temporary),uuid4().hex)
                    result=restore_backup(directory/f'{identifier}.zip',Path(temporary)/'restored',source_fd=fd)
                    current=os.stat(f'{identifier}.zip',dir_fd=parent,follow_symlinks=False)
                    signature=lambda value:(value.st_dev,value.st_ino,value.st_size,value.st_mtime_ns,value.st_ctime_ns,value.st_nlink)
                    if signature(before)!=signature(os.fstat(fd)) or signature(before)!=signature(current):
                        raise BackupError('Záloha se během kontroly změnila.')
            with self.lock: self.state='complete';self.result=result
        except Exception as error:
            with self.lock:
                self.state='failed';self.error=str(error) if isinstance(error,BackupError) else 'Jiná kontrola nebo úklid právě probíhá.' if isinstance(error,cleanup.Busy) else 'Zálohu nelze ověřit.'
        finally:
            os.close(fd);os.close(parent)

    def _run_windows(self, directory, identifier):
        from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
        try:
            with hold_directory_tree(Path(directory.anchor), directory):
                require_private_directory_acl(directory)
                path = directory / f'{identifier}.zip'
                fd = open_existing_regular_file(path)
                try:
                    before = os.fstat(fd)
                    with tempfile.TemporaryDirectory(prefix='.newsrs-verify-', dir=directory) as temporary:
                        with hold_directory_tree(directory, Path(temporary)):
                            result = restore_backup(path, Path(temporary) / 'restored')
                            after = os.fstat(fd)
                            signature = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns, value.st_nlink)
                            if signature(before) != signature(after):
                                raise BackupError('Záloha se během kontroly změnila.')
                finally:
                    os.close(fd)
            with self.lock: self.state='complete'; self.result=result
        except Exception as error:
            with self.lock:
                self.state='failed'; self.error=str(error) if isinstance(error,BackupError) else 'Zálohu nelze ověřit.'


verification=VerificationManager()


@router.get('/verification')
def verification_status(response: Response):
    response.headers['Cache-Control']='private, no-store'
    return verification.status()


class VerificationCleanupInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    name: str=Field(min_length=23,max_length=23)
    token: str=Field(min_length=32,max_length=32)
    revision: str=Field(min_length=64,max_length=64,pattern=r'^[a-f0-9]{64}$')
    confirmed: bool


@router.get('/verification/leftovers')
def verification_leftovers(response: Response,offset: int=Query(default=0,ge=0,le=100000)):
    response.headers['Cache-Control']='private, no-store'
    if sys.platform == 'win32':
        raise HTTPException(501, 'Automatický úklid dočasných kopií není na Windows zatím dostupný.')
    try:return cleanup.list_candidates(_directory('backups'),offset)
    except cleanup.Busy:raise HTTPException(409,'Kontrola zálohy nebo úklid právě probíhá.') from None
    except (OSError,BackupError,cleanup.Unsafe):raise HTTPException(409,'Dočasné složky nelze bezpečně zkontrolovat.') from None


@router.post('/verification/leftovers/remove')
def remove_verification_leftover(data: VerificationCleanupInput,response: Response):
    response.headers['Cache-Control']='private, no-store'
    if sys.platform == 'win32':
        raise HTTPException(501, 'Automatický úklid dočasných kopií není na Windows zatím dostupný.')
    if not data.confirmed:raise HTTPException(422,'Potvrďte odstranění dočasné složky.')
    try:cleanup.remove_candidate(_directory('backups'),data.name,data.token,data.revision)
    except cleanup.Busy:raise HTTPException(409,'Kontrola zálohy nebo úklid právě probíhá.') from None
    except (OSError,BackupError,cleanup.Unsafe):raise HTTPException(409,'Dočasnou složku nelze bezpečně odstranit.') from None
    return {'removed':True}


@router.post('/{backup_id}/verify',status_code=202)
def verify_local_backup(backup_id: str):
    try:
        verification.start(backup_id)
        return {'backup_id':backup_id}
    except BackupError as error:
        raise HTTPException(409,str(error),headers={'Cache-Control':'no-store'}) from None


class DatasetSelectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    target: str = Field(min_length=1, max_length=36)
    expected_revision: str | None


@router.get('/selection')
def get_dataset_selection(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        return selection_state()
    except DatasetSelectionError as error:
        raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None


@router.post('/selection')
def update_dataset_selection(data: DatasetSelectionInput, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    try:
        return select_dataset(data.target, data.expected_revision)
    except DatasetSelectionError as error:
        raise HTTPException(409, str(error), headers={'Cache-Control': 'no-store'}) from None


@router.get('')
def list_backups(offset: int = Query(default=0, ge=0, le=1000000), restore_offset: int = Query(default=0, ge=0, le=1000000)):
    if not sys.platform.startswith('linux') and sys.platform != 'win32':
        raise HTTPException(501, {'code': 'backups_unsupported',
                                 'message': 'Zálohování a obnova nejsou v tomto sestavení dostupné.'},
                            headers={'Cache-Control': 'no-store'})
    try:
        directory = _directory('backups')
        files = []
        if sys.platform == 'win32':
            from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
            with hold_directory_tree(Path(directory.anchor), directory):
                require_private_directory_acl(directory)
                for path in directory.iterdir():
                    if path.suffix != '.zip' or not _id(path.stem):
                        continue
                    try:
                        fd = open_existing_regular_file(path)
                        try:
                            info = os.fstat(fd)
                            files.append({'id': path.stem, 'size': info.st_size, 'modified': info.st_mtime})
                        finally:
                            os.close(fd)
                    except OSError:
                        continue
            files.sort(key=lambda item: (-item['modified'], item['id']))
            restored = []
            restores = _directory('restores')
            with hold_directory_tree(Path(restores.anchor), restores):
                require_private_directory_acl(restores)
                for path in restores.iterdir():
                    if not _id(path.name):
                        continue
                    try:
                        with hold_directory_tree(restores, path):
                            require_private_directory_acl(path)
                            fd = open_existing_regular_file(path / 'newsrs.sqlite3', allow_writers=True)
                            try:
                                info = os.fstat(fd)
                                restored.append({'id': path.name, 'directory': str(path), 'modified': info.st_mtime})
                            finally:
                                os.close(fd)
                    except OSError:
                        continue
            restored.sort(key=lambda item: (-item['modified'], item['id']))
            return {'backups': files[offset:offset+200], 'backup_offset': offset,
                    'next_backup_offset': offset+200 if len(files)>offset+200 and offset+200<=1000000 else None,
                    'restores': restored[restore_offset:restore_offset+200], 'restore_offset': restore_offset,
                    'next_restore_offset': restore_offset+200 if len(restored)>restore_offset+200 and restore_offset+200<=1000000 else None, 'status': manager.status(),
                    'verification': verification.status(), 'restore_available': True,
                    'verification_available': True, 'verification_cleanup_available': False, 'selection_available': True}
        for path in directory.iterdir():
            if path.suffix != '.zip' or not _id(path.stem):
                continue
            try:
                info = path.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077 and info.st_nlink == 1:
                    files.append({'id': path.stem, 'size': info.st_size, 'modified': info.st_mtime})
            except OSError:
                continue
        files.sort(key=lambda item: (-item['modified'], item['id']))
        restores = _directory('restores')
        restored = []
        for path in restores.iterdir():
            if not _id(path.name):
                continue
            try:
                info = path.lstat()
                database = (path / 'newsrs.sqlite3').lstat()
                if (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
                    and stat.S_ISREG(database.st_mode) and database.st_uid == os.getuid() and not database.st_mode & 0o077):
                    restored.append({'id': path.name, 'directory': str(path), 'modified': info.st_mtime})
            except OSError:
                continue
        restored.sort(key=lambda item: (-item['modified'], item['id']))
        return {'backups': files[offset:offset+200], 'backup_offset': offset,
                'next_backup_offset': offset+200 if len(files)>offset+200 and offset+200<=1000000 else None,
                'restores': restored[restore_offset:restore_offset+200], 'restore_offset': restore_offset,
                    'next_restore_offset': restore_offset+200 if len(restored)>restore_offset+200 and restore_offset+200<=1000000 else None, 'status': manager.status(), 'verification':verification.status(), 'restore_available': True, 'verification_available': True, 'verification_cleanup_available': True, 'selection_available': True}
    except (BackupError, OSError) as error:
        raise HTTPException(409, str(error)) from None


@router.post('', status_code=202)
def start_backup():
    try:
        return {'backup_id': manager.start()}
    except BackupError as error:
        raise HTTPException(409, str(error)) from None


class BackupResponse(StreamingResponse):
    def __init__(self, fd: int, size: int):
        self.fd = fd
        def chunks():
            remaining = size
            while remaining:
                block = os.read(fd, min(BUFFER, remaining))
                if not block: break
                remaining -= len(block)
                yield block
        super().__init__(chunks(), media_type='application/zip', headers={
            'Content-Disposition': 'attachment; filename="NewsRS-zaloha.zip"', 'Content-Length': str(size),
            'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            os.close(self.fd)


@router.get('/{backup_id}/download')
def download_backup(backup_id: str):
    if not _id(backup_id):
        raise HTTPException(404, 'Záloha nebyla nalezena.')
    try:
        directory = _directory('backups')
        if sys.platform == 'win32':
            from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
            with hold_directory_tree(Path(directory.anchor), directory):
                require_private_directory_acl(directory)
                fd = open_existing_regular_file(directory / f'{backup_id}.zip')
            try:
                return BackupResponse(fd, os.fstat(fd).st_size)
            except Exception:
                os.close(fd)
                raise
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open(f'{backup_id}.zip', os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        finally:
            os.close(parent)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            os.close(fd)
            raise HTTPException(409, 'Zálohu nelze bezpečně otevřít.')
        try: return BackupResponse(fd, info.st_size)
        except Exception: os.close(fd); raise
    except FileNotFoundError:
        raise HTTPException(404, 'Záloha nebyla nalezena.') from None
    except (OSError, BackupError):
        raise HTTPException(409, 'Zálohu nelze bezpečně otevřít.') from None


async def _finish_thread_before_cancel(function, *args):
    """Keep resources alive until the blocking operation has really stopped."""
    operation = asyncio.create_task(asyncio.to_thread(function, *args))
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(operation)
            break
        except asyncio.CancelledError:
            if operation.cancelled():
                raise
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    return result


def _restore_local_backup(identifier: str):
    """Restore an already stored private archive without a second upload copy."""
    directory = _directory('backups')
    restores = _directory('restores')
    target_id = str(uuid4())
    archive = directory / f'{identifier}.zip'
    if sys.platform == 'win32':
        from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
        with hold_directory_tree(Path(directory.anchor), directory), hold_directory_tree(Path(restores.anchor), restores):
            require_private_directory_acl(directory); require_private_directory_acl(restores)
            fd = open_existing_regular_file(archive)
            try:
                # The read handle prevents replacement or writes while restore_backup
                # opens the same path with its own verified Windows handle.
                result = restore_backup(archive, restores / target_id)
            finally:
                os.close(fd)
    else:
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open(f'{identifier}.zip', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
                    raise BackupError('Zálohu nelze bezpečně otevřít.')
                result = restore_backup(archive, restores / target_id, source_fd=fd)
            finally:
                os.close(fd)
        finally:
            os.close(parent)
    return {'restore_id': target_id, 'directory': str(restores / target_id), **result}


@router.post('/{backup_id}/restore-local')
async def restore_local_backup(backup_id: str):
    if not _id(backup_id):
        raise HTTPException(404, 'Záloha nebyla nalezena.')
    try:
        return await _finish_thread_before_cancel(_restore_local_backup, backup_id)
    except FileNotFoundError:
        raise HTTPException(404, 'Záloha nebyla nalezena.') from None
    except BackupError as error:
        raise HTTPException(409, str(error)) from None
    except OSError:
        raise HTTPException(409, 'Zálohu nelze bezpečně otevřít nebo obnovit.') from None


@router.post('/restore')
async def restore_upload(request: Request):
    length = request.headers.get('content-length')
    try:
        if length is not None and (int(length) < 0 or int(length) > MAX_UPLOAD):
            raise HTTPException(413, 'Záloha je příliš velká.')
    except ValueError:
        raise HTTPException(400, 'Neplatná velikost zálohy.') from None
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/zip':
        raise HTTPException(415, 'Vyberte soubor zálohy NewsRS ve formátu ZIP.')
    if sys.platform == 'win32':
        return await _restore_upload_windows(request, length)
    try:
        incoming = _directory('backup-incoming')
        restores = _directory('restores')
        if length is not None and shutil.disk_usage(incoming).free < int(length) * 2 + 128 * 1024**2:
            raise HTTPException(409, 'Pro načtení a obnovu zálohy není dost volného místa.')
        identifier = str(uuid4())
        partial = incoming / f'{identifier}.upload'
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except (OSError, BackupError):
        raise HTTPException(409, 'Složku pro obnovu nelze připravit.') from None
    total = 0
    last_check = 0
    try:
        with os.fdopen(fd, 'wb') as output:
            async for block in request.stream():
                total += len(block)
                if total > MAX_UPLOAD:
                    raise HTTPException(413, 'Záloha je příliš velká.')
                if total - last_check >= 64 * 1024**2:
                    if shutil.disk_usage(incoming).free < 128 * 1024**2:
                        raise HTTPException(409, 'V úložišti dochází místo; obnova byla zastavena.')
                    last_check = total
                await _finish_thread_before_cancel(output.write, block)
            await _finish_thread_before_cancel(output.flush)
            await _finish_thread_before_cancel(os.fsync, output.fileno())
        result = await _finish_thread_before_cancel(restore_backup, partial, restores / identifier)
        return {'restore_id': identifier, 'directory': str(restores / identifier), **result}
    except BackupError as error:
        raise HTTPException(409, str(error)) from None
    except OSError:
        raise HTTPException(409, 'Zálohu nelze uložit nebo obnovit.') from None
    finally:
        try: partial.unlink()
        except FileNotFoundError: pass


async def _restore_upload_windows(request: Request, length: str | None):
    from newsrs.windows_files import (create_new_regular_file, delete_open_file_on_close,
                                      hold_directory_tree, open_existing_regular_file,
                                      require_private_directory_acl)
    try:
        incoming, restores = _directory('backup-incoming'), _directory('restores')
        with hold_directory_tree(Path(incoming.anchor), incoming), hold_directory_tree(Path(restores.anchor), restores):
            require_private_directory_acl(incoming)
            require_private_directory_acl(restores)
            if length is not None and shutil.disk_usage(incoming).free < int(length) * 2 + 128 * 1024**2:
                raise HTTPException(409, 'Pro načtení a obnovu zálohy není dost volného místa.')
            identifier = str(uuid4())
            partial = incoming / f'{identifier}.upload'
            fd = create_new_regular_file(partial)
            try:
                total = last_check = 0
                with os.fdopen(fd, 'wb') as output:
                    async for block in request.stream():
                        total += len(block)
                        if total > MAX_UPLOAD:
                            raise HTTPException(413, 'Záloha je příliš velká.')
                        if total - last_check >= 64 * 1024**2:
                            if shutil.disk_usage(incoming).free < 128 * 1024**2:
                                raise HTTPException(409, 'V úložišti dochází místo; obnova byla zastavena.')
                            last_check = total
                        output.write(block)
                    output.flush()
                    os.fsync(output.fileno())
                result = await _finish_thread_before_cancel(restore_backup, partial, restores / identifier)
                return {'restore_id': identifier, 'directory': str(restores / identifier), **result}
            finally:
                try:
                    cleanup_fd = open_existing_regular_file(partial, for_delete=True)
                    try: delete_open_file_on_close(cleanup_fd)
                    finally: os.close(cleanup_fd)
                except FileNotFoundError:
                    pass
    except BackupError as error:
        raise HTTPException(409, str(error)) from None
    except OSError:
        raise HTTPException(409, 'Zálohu nelze bezpečně uložit nebo obnovit.') from None
