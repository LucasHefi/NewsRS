"""Read-only identities of partial model files; no directories are created.

The shared VAE partial is explicitly distinguished from the model variant.
"""
import os
import sys
import time
from typing import Literal

from pydantic import BaseModel,ConfigDict,Field,model_validator

from newsrs.db import default_database_path
from newsrs.model_catalog import REVISION,files_for_model
from newsrs.model_downloads import DownloadError,_check_directory,_open_owned,managed_directory_fd
from newsrs.model_lifecycle import file_identity
from newsrs.models_api import ModelId


class Partial(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    kind:Literal['model','shared_vae']
    present:bool
    identity:str|None=Field(pattern=r'^[0-9a-f]{64}$')
    size_bytes:int|None=Field(ge=0,le=2**53-1)
    expected_size_bytes:int=Field(ge=1,le=2**53-1)

    @model_validator(mode='after')
    def coherent(self):
        if self.present!=(self.identity is not None and self.size_bytes is not None):raise ValueError('Neúplný stav souboru.')
        if not self.present and (self.identity is not None or self.size_bytes is not None):raise ValueError('Neplatný stav souboru.')
        if self.size_bytes is not None and self.size_bytes>self.expected_size_bytes:raise ValueError('Neplatná velikost.')
        return self


class Context(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    model:ModelId
    state:Literal['available','unsafe','unavailable','unsupported']
    files:list[Partial]|None
    observed_at:float=Field(ge=0,allow_inf_nan=False)

    @model_validator(mode='after')
    def coherent(self):
        if self.state=='available':
            if self.files is None or [item.kind for item in self.files]!=['model','shared_vae']:raise ValueError('Neúplný seznam.')
            expected=files_for_model(self.model)
            if any(item.expected_size_bytes!=spec.size for item,spec in zip(self.files,expected)):raise ValueError('Neplatná velikost manifestu.')
        elif self.files is not None:raise ValueError('Neočekávaný seznam.')
        return self


def _absent(model):
    return [Partial(kind=kind,present=False,identity=None,size_bytes=None,expected_size_bytes=spec.size)
            for kind,spec in zip(('model','shared_vae'),files_for_model(model))]


def snapshot(model:ModelId) -> Context:
    if not sys.platform.startswith('linux'):return Context(model=model,state='unsupported',files=None,observed_at=time.time())
    directory=None
    try:
        directory=os.open(default_database_path().parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        _check_directory(directory)
        for part in ('models','yue2-gguf',REVISION):
            try:child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=directory)
            except FileNotFoundError:return Context(model=model,state='available',files=_absent(model),observed_at=time.time())
            try:_check_directory(child)
            except BaseException:os.close(child);raise
            os.close(directory);directory=child
        result=[]
        for kind,spec in zip(('model','shared_vae'),files_for_model(model)):
            name=spec.name+'.part'
            try:first=os.stat(name,dir_fd=directory,follow_symlinks=False)
            except FileNotFoundError:
                result.append(Partial(kind=kind,present=False,identity=None,size_bytes=None,expected_size_bytes=spec.size));continue
            try:fd=_open_owned(directory,name,os.O_RDONLY)
            except DownloadError:return Context(model=model,state='unsafe',files=None,observed_at=time.time())
            try:
                opened=os.fstat(fd);after=os.stat(name,dir_fd=directory,follow_symlinks=False)
                identity=file_identity(name,opened)
                if file_identity(name,first)!=identity or file_identity(name,after)!=identity:
                    return Context(model=model,state='unavailable',files=None,observed_at=time.time())
                if not 0<=opened.st_size<=spec.size:return Context(model=model,state='unsafe',files=None,observed_at=time.time())
                result.append(Partial(kind=kind,present=True,identity=identity,size_bytes=opened.st_size,expected_size_bytes=spec.size))
            finally:os.close(fd)
        return Context(model=model,state='available',files=result,observed_at=time.time())
    except (OSError,DownloadError,ValueError):return Context(model=model,state='unavailable',files=None,observed_at=time.time())
    finally:
        if directory is not None:os.close(directory)


def discard_if_current(expected:Context,*,deadline:float|None=None) -> int:
    """Discard the exact observed partial set under the download lock.

    A later unlink or fsync error can follow a partial side effect. Callers
    must journal the operation and report uncertainty rather than retry it.
    Callers must enforce authorization, confirmation and one-shot dispatch.
    """
    checked=Context.model_validate(expected.model_dump())
    if not sys.platform.startswith('linux') or checked.state!='available':raise DownloadError('Stav rozpracovaných souborů nelze ověřit.')
    import fcntl
    directory=managed_directory_fd();lock=None;opened=[]
    try:
        lock=_open_owned(directory,'.download.lock',os.O_RDWR|os.O_CREAT)
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise DownloadError('Nejprve zastavte přípravu modelu.') from None
        if deadline is not None and time.time()>=deadline:raise DownloadError('Platnost žádosti vypršela.')
        entries=[]
        for item,spec in zip(checked.files,files_for_model(checked.model)):
            name=spec.name+'.part'
            try:info=os.stat(name,dir_fd=directory,follow_symlinks=False)
            except FileNotFoundError:
                if item.present:raise DownloadError('Rozpracované soubory se změnily.') from None
                continue
            if not item.present:raise DownloadError('Rozpracované soubory se změnily.')
            fd=_open_owned(directory,name,os.O_RDONLY);opened.append(fd);current=os.fstat(fd)
            if (file_identity(name,info)!=item.identity or file_identity(name,current)!=item.identity
                    or current.st_size!=item.size_bytes):raise DownloadError('Rozpracované soubory se změnily.')
            entries.append((name,item.identity,item.size_bytes))
        for name,identity,_ in entries:
            if deadline is not None and time.time()>=deadline:raise DownloadError('Platnost žádosti vypršela; část již mohla být odstraněna.')
            if file_identity(name,os.stat(name,dir_fd=directory,follow_symlinks=False))!=identity:
                raise DownloadError('Rozpracované soubory se změnily; část již mohla být odstraněna.')
            os.unlink(name,dir_fd=directory)
        os.fsync(directory)
        return sum(size for _,_,size in entries)
    except OSError:
        raise DownloadError('Rozpracované soubory nelze odstranit; část již mohla být odstraněna.') from None
    finally:
        for fd in opened:os.close(fd)
        if lock is not None:os.close(lock)
        os.close(directory)
