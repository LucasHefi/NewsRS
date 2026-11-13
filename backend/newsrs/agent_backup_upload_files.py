"""Linux-only staging primitives for resumable backup uploads.

Callers must hold their durable upload transaction while using these helpers.
Publishing is deliberately split: persist an in-flight state before linking,
then persist the final outcome only after unlinking the stage and syncing the
parent. A crash after the unlink leaves an uncertain result, not a replay.
"""
from contextlib import contextmanager
from hashlib import sha256
import os
import stat
import sys
from newsrs.music_styles import canonical_id

CHUNK=256*1024
MAX_UPLOAD=100*1024**3

class UnsafeUpload(Exception): pass
class UploadConflict(Exception): pass

def _name(identifier):
    try:canonical_id(identifier)
    except ValueError:raise UnsafeUpload('Invalid identifier') from None
    return '.'+identifier+'.agent-backup-part',identifier+'.zip'

def _identity(info):return (info.st_dev,info.st_ino)
def _safe_file(info,links=1):
    return stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and not info.st_mode & 0o077 and info.st_nlink==links

@contextmanager
def directory():
    if not sys.platform.startswith('linux'):raise UnsafeUpload('Unsupported platform')
    from newsrs.backup_api import _directory
    root=_directory('backups');fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd);path_info=os.stat(root,follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode & 0o077 or _identity(info)!=_identity(path_info):raise UnsafeUpload('Unsafe backup directory')
        yield fd
    finally:os.close(fd)

def create_stage(parent,identifier):
    stage,_=_name(identifier)
    fd=os.open(stage,os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CREAT|os.O_EXCL,0o600,dir_fd=parent)
    try:
        info=os.fstat(fd)
        if not _safe_file(info):raise UnsafeUpload('Unsafe staging file')
        os.fsync(parent)
        return _identity(info)
    finally:os.close(fd)

def open_stage(parent,identifier,identity):
    stage,_=_name(identifier)
    flags=os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK
    fd=os.open(stage,flags,dir_fd=parent)
    try:
        info=os.fstat(fd);named=os.stat(stage,dir_fd=parent,follow_symlinks=False)
        if not _safe_file(info) or _identity(info)!=_identity(named) or _identity(info)!=identity:raise UnsafeUpload('Unsafe staging file')
        return fd
    except BaseException:os.close(fd);raise

def write_part(parent,identifier,identity,committed,offset,content,total):
    if type(committed) is not int or type(offset) is not int or type(total) is not int or not isinstance(content,bytes) or not 1<=len(content)<=CHUNK or not 1<=total<=MAX_UPLOAD or not 0<=committed<=total or not 0<=offset<=committed or offset+len(content)>total or (offset<committed and offset+len(content)>committed):raise UploadConflict('Invalid part')
    fd=open_stage(parent,identifier,identity)
    try:
        length=os.fstat(fd).st_size
        if length<committed:raise UploadConflict('Missing committed bytes')
        if length>committed:os.ftruncate(fd,committed);os.fsync(fd)
        if offset<committed:
            if os.pread(fd,len(content),offset)!=content:raise UploadConflict('Conflicting replay')
            return committed
        space=os.fstatvfs(parent);free=space.f_bavail*space.f_frsize
        if free<len(content)+128*1024**2:raise UploadConflict('Insufficient disk space')
        written=0
        while written<len(content):
            count=os.pwrite(fd,content[written:],offset+written)
            if count<=0:raise OSError('Short write')
            written+=count
        os.fsync(fd)
        return offset+written
    finally:os.close(fd)

def link_complete(parent,identifier,identity,size,digest):
    stage,final=_name(identifier)
    if type(size) is not int or not 1<=size<=MAX_UPLOAD or not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):raise UnsafeUpload('Invalid expected upload')
    fd=open_stage(parent,identifier,identity)
    try:
        before=os.fstat(fd)
        if before.st_size!=size:raise UploadConflict('Incomplete upload')
        h=sha256();offset=0
        while offset<size:
            part=os.pread(fd,min(1024*1024,size-offset),offset)
            if not part:raise UploadConflict('Incomplete upload')
            h.update(part);offset+=len(part)
        after=os.fstat(fd)
        signature=lambda x:(x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns,x.st_ctime_ns,x.st_nlink)
        if signature(before)!=signature(after) or h.hexdigest()!=digest or _identity(after)!=_identity(os.stat(stage,dir_fd=parent,follow_symlinks=False)):raise UploadConflict('Upload changed or digest differs')
        os.fsync(fd)
        # Link the verified open inode, not the mutable staging pathname.
        # If procfs is unavailable the operation fails closed.
        try:os.link('/proc/self/fd/'+str(fd),final,dst_dir_fd=parent,follow_symlinks=True)
        except FileExistsError:raise UploadConflict('Backup identifier already exists') from None
        linked=os.stat(final,dir_fd=parent,follow_symlinks=False)
        if not _safe_file(linked,2) or _identity(linked)!=_identity(after):raise UnsafeUpload('Published file changed')
        os.fsync(parent)
    finally:os.close(fd)

def finish_link(parent,identifier,identity):
    stage,final=_name(identifier)
    a=os.stat(stage,dir_fd=parent,follow_symlinks=False);b=os.stat(final,dir_fd=parent,follow_symlinks=False)
    if not _safe_file(a,2) or not _safe_file(b,2) or _identity(a)!=_identity(b) or _identity(a)!=identity:raise UnsafeUpload('Cannot reconcile published file')
    os.unlink(stage,dir_fd=parent);os.fsync(parent)

def remove_stage(parent,identifier,identity):
    stage,_=_name(identifier)
    try:fd=open_stage(parent,identifier,identity)
    except FileNotFoundError:return
    try:
        opened=os.fstat(fd);named=os.stat(stage,dir_fd=parent,follow_symlinks=False)
        if not _safe_file(opened) or _identity(opened)!=_identity(named):raise UnsafeUpload('Stage changed')
        os.unlink(stage,dir_fd=parent);os.fsync(parent)
    finally:os.close(fd)
