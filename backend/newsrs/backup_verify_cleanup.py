"""Explicit cleanup of marked temporary test restores; never removes a backup."""
from contextlib import contextmanager
from hashlib import sha256
from hmac import compare_digest
import os
from pathlib import Path
import re
import shutil
import stat

NAME=re.compile(r'\.newsrs-verify-[a-z0-9_]{8}\Z',re.ASCII)
TOKEN=re.compile(r'[a-f0-9]{32}\Z',re.ASCII)
MARKER='.newsrs-verify-managed-v1'
LOCK='.newsrs-verify.lock'
PAGE_SIZE=20
MAX_ENTRIES=100010
MAX_DEPTH=8
MAX_DIRECTORY_ENTRIES=100000

class Unsafe(Exception): pass
class Busy(Exception): pass

@contextmanager
def operation_lock(root: Path):
    import fcntl
    fd=os.open(root/LOCK,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_nlink!=1:raise Unsafe()
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise Busy() from None
        yield
    finally:os.close(fd)

def mark(directory: Path, token: str):
    if not TOKEN.fullmatch(token):raise Unsafe()
    fd=os.open(directory/MARKER,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        if os.write(fd,token.encode('ascii'))!=32:raise Unsafe()
        os.fsync(fd)
    finally:os.close(fd)

def same(a,b):return (a.st_dev,a.st_ino,a.st_mode)==(b.st_dev,b.st_ino,b.st_mode)

def inspect(parent, name):
    folder=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
    try:
        info=os.fstat(folder)
        if (info.st_uid!=os.getuid() or info.st_mode & 0o077 or info.st_dev!=os.fstat(parent).st_dev
                or not same(info,os.stat(name,dir_fd=parent,follow_symlinks=False))):raise Unsafe()
        marker=os.open(MARKER,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=folder)
        try:
            mi=os.fstat(marker)
            if not stat.S_ISREG(mi.st_mode) or mi.st_uid!=os.getuid() or mi.st_mode & 0o077 or mi.st_nlink!=1 or mi.st_size!=32:raise Unsafe()
            token=os.read(marker,33).decode('ascii')
            if not TOKEN.fullmatch(token) or not same(mi,os.stat(MARKER,dir_fd=folder,follow_symlinks=False)):raise Unsafe()
        finally:os.close(marker)
        total={'entries':0,'bytes':0};digest=sha256(token.encode('ascii'))
        signature=lambda item:(item.st_dev,item.st_ino,item.st_mode,item.st_size,item.st_mtime_ns,item.st_ctime_ns,item.st_nlink)
        def walk(fd,depth):
            if depth>MAX_DEPTH:raise Unsafe()
            before=os.fstat(fd);names=[]
            with os.scandir(fd) as entries:
                for entry in entries:
                    total['entries']+=1
                    if total['entries']>MAX_ENTRIES:raise Unsafe()
                    names.append(entry.name)
            for name in sorted(names):
                item=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if item.st_uid!=os.getuid() or item.st_dev!=info.st_dev:raise Unsafe()
                encoded=os.fsencode(name);digest.update(len(encoded).to_bytes(4,'big'));digest.update(encoded)
                digest.update(repr(signature(item)).encode('ascii'))
                if stat.S_ISREG(item.st_mode):
                    if item.st_nlink!=1 or item.st_mode & 0o077:raise Unsafe()
                    total['bytes']+=item.st_size
                elif stat.S_ISDIR(item.st_mode):
                    if item.st_mode & 0o077:raise Unsafe()
                    child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                    try:
                        if not same(item,os.fstat(child)):raise Unsafe()
                        walk(child,depth+1)
                    finally:os.close(child)
                else:raise Unsafe()
            if signature(before)!=signature(os.fstat(fd)):raise Unsafe()
            digest.update(b'\0')
        walk(folder,0)
        total['revision']=digest.hexdigest()
        return folder,info,token,total
    except BaseException:
        os.close(folder);raise

def list_candidates(root: Path,offset: int=0):
    with operation_lock(root):
        parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            items=[];names=[]
            with os.scandir(parent) as entries:
                for index,entry in enumerate(entries):
                    if index>=MAX_DIRECTORY_ENTRIES:raise Unsafe()
                    if NAME.fullmatch(entry.name):names.append(entry.name)
            names.sort()
            for name in names[offset:offset+PAGE_SIZE]:
                try:
                    fd,_,token,total=inspect(parent,name);os.close(fd)
                    items.append({'name':name,'state':'ready','token':token,'bytes':total['bytes'],'revision':total['revision']})
                except (OSError,ValueError,UnicodeError,Unsafe):
                    items.append({'name':name,'state':'manual','token':None,'bytes':None,'revision':None})
            next_offset=offset+PAGE_SIZE if offset+PAGE_SIZE<len(names) else None
            return {'items':items,'offset':offset,'next_offset':next_offset}
        finally:os.close(parent)

def remove_candidate(root: Path,name: str,token: str,revision: str):
    if not NAME.fullmatch(name) or not TOKEN.fullmatch(token) or not re.fullmatch(r'[a-f0-9]{64}',revision):raise Unsafe()
    with operation_lock(root):
        parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            folder,info,current,total=inspect(parent,name)
            try:
                if current!=token or not compare_digest(total['revision'],revision) or not same(os.fstat(folder),os.stat(name,dir_fd=parent,follow_symlinks=False)) or not shutil.rmtree.avoids_symlink_attacks:raise Unsafe()
                shutil.rmtree(name,dir_fd=parent)
                # A successful result must also persist the directory entry removal.
                # An fsync failure is intentionally reported as uncertain by callers.
                os.fsync(parent)
            finally:os.close(folder)
        finally:os.close(parent)
