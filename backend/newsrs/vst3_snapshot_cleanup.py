"""Explicit cleanup of recognised Flatpak VST3 snapshots after a crash."""
import os
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat

from newsrs import vst3_flatpak

NAME = re.compile(r'newsrs-vst3-snapshot-[a-z0-9_]{8}\Z', re.ASCII)
TOKEN = re.compile(r'[a-f0-9]{32}\Z', re.ASCII)
MAX_ENTRIES = 4100
MAX_BYTES = 512 * 1024 * 1024 + 4096
MAX_DEPTH = 33
PAGE_SIZE = 50


class SnapshotUnsafe(Exception):
    pass


def _same(a, b):
    return (a.st_dev, a.st_ino, a.st_mode) == (b.st_dev, b.st_ino, b.st_mode)


def _open_directory(parent, name):
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or not _same(info, os.stat(name, dir_fd=parent, follow_symlinks=False))):
            raise SnapshotUnsafe()
        return fd, info
    except BaseException:
        os.close(fd)
        raise


def _marker(folder):
    fd = os.open(vst3_flatpak.MANAGED_MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_nlink != 1 or info.st_size != 32):
            raise SnapshotUnsafe()
        value = os.read(fd, 33).decode('ascii')
        if not TOKEN.fullmatch(value) or not _same(info, os.stat(vst3_flatpak.MANAGED_MARKER, dir_fd=folder, follow_symlinks=False)):
            raise SnapshotUnsafe()
        return value
    finally:
        os.close(fd)


def _tree(folder, device, *, make_writable=False, include_identity=False):
    """Bound and validate all entries before making a private tree removable."""
    totals = {'entries': 0, 'bytes': 0}
    records=[]
    def walk(fd, depth, parts):
        if depth > MAX_DEPTH:
            raise SnapshotUnsafe()
        if make_writable:
            os.fchmod(fd, 0o700)
        with os.scandir(fd) as entries:
            for entry in entries:
                totals['entries'] += 1
                if totals['entries'] > MAX_ENTRIES:
                    raise SnapshotUnsafe()
                info = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
                if include_identity:
                    records.append(([*parts,entry.name],info.st_dev,info.st_ino,info.st_mode,info.st_uid,info.st_nlink,info.st_size,info.st_mtime_ns,info.st_ctime_ns))
                if info.st_uid != os.getuid() or info.st_dev != device:
                    raise SnapshotUnsafe()
                if stat.S_ISREG(info.st_mode):
                    if info.st_nlink != 1:
                        raise SnapshotUnsafe()
                    totals['bytes'] += info.st_size
                    if totals['bytes'] > MAX_BYTES:
                        raise SnapshotUnsafe()
                elif stat.S_ISDIR(info.st_mode):
                    if info.st_mode & 0o022:
                        raise SnapshotUnsafe()
                    child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    try:
                        if not _same(info, os.fstat(child)):
                            raise SnapshotUnsafe()
                        walk(child, depth + 1, [*parts,entry.name])
                    finally:
                        os.close(child)
                else:
                    raise SnapshotUnsafe()
    walk(folder, 0, [])
    if include_identity:
        root=os.fstat(folder)
        payload={'root':(root.st_dev,root.st_ino,root.st_mode,root.st_uid,root.st_nlink,root.st_mtime_ns,root.st_ctime_ns),
                 'entries':sorted(records,key=lambda item:item[0])}
        totals['identity']=hashlib.sha256(json.dumps(payload,ensure_ascii=True,separators=(',',':')).encode('ascii')).hexdigest()
    return totals


def _inspect(parent, name, *, include_identity=False):
    folder, info = _open_directory(parent, name)
    try:
        if info.st_dev != os.fstat(parent).st_dev:
            raise SnapshotUnsafe()
        token = _marker(folder)
        names = set()
        with os.scandir(folder) as entries:
            for entry in entries:
                names.add(entry.name)
                if len(names) > 4:
                    raise SnapshotUnsafe()
        required = {vst3_flatpak.MARKER, vst3_flatpak.MANAGED_MARKER}
        others = names - required - {'vst3-host'}
        if not required <= names or len(others) > 1 or any(not value.lower().endswith('.vst3') for value in others):
            raise SnapshotUnsafe()
        if 'vst3-host' in names and not stat.S_ISREG(os.stat('vst3-host', dir_fd=folder, follow_symlinks=False).st_mode):
            raise SnapshotUnsafe()
        marker = os.stat(vst3_flatpak.MARKER, dir_fd=folder, follow_symlinks=False)
        if (not stat.S_ISREG(marker.st_mode) or marker.st_uid != os.getuid() or marker.st_mode & 0o077
                or marker.st_nlink != 1 or marker.st_size != 0):
            raise SnapshotUnsafe()
        totals = _tree(folder, info.st_dev, include_identity=include_identity)
        if include_identity:
            after=os.fstat(folder)
            if (info.st_dev,info.st_ino,info.st_mode,info.st_mtime_ns,info.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_mode,after.st_mtime_ns,after.st_ctime_ns):raise SnapshotUnsafe()
        return folder, info, token, totals
    except BaseException:
        os.close(folder)
        raise


def list_snapshots():
    if not vst3_flatpak.in_flatpak():
        return {'supported': False, 'busy': False, 'items': [], 'truncated': False}
    root = vst3_flatpak.snapshot_parent()
    try:
        with vst3_flatpak.snapshot_lock(root):
            root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                items = []
                truncated = False
                with os.scandir(root_fd) as entries:
                    for entry in entries:
                        if not NAME.fullmatch(entry.name):
                            continue
                        if len(items) == PAGE_SIZE:
                            truncated = True; break
                        try:
                            fd, _, token, totals = _inspect(root_fd, entry.name)
                            os.close(fd)
                            items.append({'name': entry.name, 'state': 'ready', 'token': token, 'size_bytes': totals['bytes']})
                        except (OSError, ValueError, UnicodeError, SnapshotUnsafe):
                            items.append({'name': entry.name, 'state': 'manual', 'token': None, 'size_bytes': None})
                items.sort(key=lambda item: item['name'])
                return {'supported': True, 'busy': False, 'items': items, 'truncated': truncated}
            finally:
                os.close(root_fd)
    except vst3_flatpak.SnapshotBusy:
        return {'supported': True, 'busy': True, 'items': [], 'truncated': False}


def inspect_snapshot(name,token):
    if not vst3_flatpak.in_flatpak() or not NAME.fullmatch(name) or not TOKEN.fullmatch(token):raise SnapshotUnsafe()
    root=vst3_flatpak.snapshot_parent()
    with vst3_flatpak.snapshot_lock(root):
        parent=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            folder,_,current,totals=_inspect(parent,name,include_identity=True)
            try:
                if current!=token:raise SnapshotUnsafe()
                return {'name':name,'token':token,'identity':totals['identity'],'size_bytes':totals['bytes']}
            finally:os.close(folder)
        finally:os.close(parent)


def remove_snapshot(name, token, *, expected_identity=None, expected_size_bytes=None, deadline=None, mutation_guard=None):
    if not vst3_flatpak.in_flatpak() or not NAME.fullmatch(name) or not TOKEN.fullmatch(token):
        raise SnapshotUnsafe()
    root = vst3_flatpak.snapshot_parent()
    with vst3_flatpak.snapshot_lock(root):
        parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            guarded=expected_identity is not None or expected_size_bytes is not None
            if guarded and (not isinstance(expected_identity,str) or not re.fullmatch(r'[0-9a-f]{64}',expected_identity)
                            or type(expected_size_bytes) is not int or not 0<=expected_size_bytes<=MAX_BYTES):raise SnapshotUnsafe()
            folder, info, current, totals = _inspect(parent, name, include_identity=guarded)
            try:
                if current != token:
                    raise SnapshotUnsafe()
                if guarded and (totals['identity']!=expected_identity or totals['bytes']!=expected_size_bytes):raise SnapshotUnsafe()
                from contextlib import nullcontext
                import time
                with mutation_guard() if mutation_guard is not None else nullcontext():
                    if deadline is not None and time.time()>=deadline:raise SnapshotUnsafe()
                    _tree(folder, info.st_dev, make_writable=True)
                    if deadline is not None and time.time()>=deadline:raise SnapshotUnsafe()
                    if not _same(os.fstat(folder), os.stat(name, dir_fd=parent, follow_symlinks=False)):
                        raise SnapshotUnsafe()
                    # CPython's fd-based implementation does not follow symlinks.
                    if not shutil.rmtree.avoids_symlink_attacks:
                        raise SnapshotUnsafe()
                    shutil.rmtree(name, dir_fd=parent)
                    os.fsync(parent)
            finally:
                os.close(folder)
        finally:
            os.close(parent)
