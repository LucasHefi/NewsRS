"""Copy a VST3 bundle and its host into a bounded private temporary snapshot."""
from contextlib import contextmanager, nullcontext
import hashlib
import os
import secrets
from pathlib import Path
import stat
import struct
import tempfile

from newsrs.vst3_process import Vst3Error, _validate_path
from newsrs import vst3_flatpak

_MAX_FILES = 4096
_MAX_BYTES = 512 * 1024 * 1024
_MAX_DEPTH = 32


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _part(digest, kind: bytes, name: bytes):
    digest.update(kind); digest.update(struct.pack('<I', len(name))); digest.update(name)


def _copy_file(fd, expected, destination: Path, digest, stats):
    before = os.fstat(fd)
    if not stat.S_ISREG(before.st_mode) or _signature(before) != _signature(expected):
        raise Vst3Error('Soubor efektu se změnil nebo není bezpečně dostupný.')
    stats['files'] += 1; stats['entries'] += 1; stats['bytes'] += before.st_size
    if stats['entries'] > _MAX_FILES or stats['bytes'] > _MAX_BYTES:
        raise Vst3Error('Balík efektu překračuje povolenou velikost.')
    digest.update(struct.pack('<Q', before.st_size))
    digest.update(b'X' if before.st_mode & 0o111 else b'-')
    with destination.open('xb') as output:
        remaining = before.st_size
        while remaining:
            data = os.read(fd, min(1024 * 1024, remaining))
            if not data:
                raise Vst3Error('Soubor efektu se během kopírování změnil.')
            digest.update(data); output.write(data)
            remaining -= len(data)
        if os.read(fd, 1):
            raise Vst3Error('Soubor efektu se během kopírování změnil.')
    after = os.fstat(fd)
    if _signature(before) != _signature(after) or destination.stat().st_size != before.st_size:
        raise Vst3Error('Soubor efektu se během kopírování změnil.')
    destination.chmod(0o500 if before.st_mode & 0o111 else 0o400)


def _copy_dir(fd, expected, destination: Path, relative: bytes, digest, stats, depth: int):
    before = os.fstat(fd)
    if not stat.S_ISDIR(before.st_mode) or _signature(before) != _signature(expected) or depth > _MAX_DEPTH:
        raise Vst3Error('Složku efektu nelze bezpečně zkopírovat.')
    stats['entries'] += 1
    if stats['entries'] > _MAX_FILES:
        raise Vst3Error('Balík efektu překračuje povolenou velikost.')
    destination.mkdir(mode=0o700)
    _part(digest, b'D', relative)
    names = []
    with os.scandir(fd) as entries:
        for entry in entries:
            names.append(entry.name)
            if len(names) + stats['entries'] > _MAX_FILES:
                raise Vst3Error('Balík efektu překračuje povolenou velikost.')
    for name in sorted(names, key=os.fsencode):
        encoded = os.fsencode(name)
        if name in ('.', '..') or b'/' in encoded or b'\x00' in encoded:
            raise Vst3Error('Balík efektu obsahuje neplatný název.')
        child_relative = relative + b'/' + encoded
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        if stat.S_ISDIR(info.st_mode): flags |= os.O_DIRECTORY
        elif not stat.S_ISREG(info.st_mode):
            raise Vst3Error('Balík efektu obsahuje nepodporovaný odkaz nebo soubor.')
        child = os.open(name, flags, dir_fd=fd)
        try:
            if stat.S_ISDIR(info.st_mode):
                _copy_dir(child, info, destination / name, child_relative, digest, stats, depth + 1)
            else:
                _part(digest, b'F', child_relative)
                _copy_file(child, info, destination / name, digest, stats)
            if _signature(os.stat(name, dir_fd=fd, follow_symlinks=False)) != _signature(info):
                raise Vst3Error('Balík efektu se během kopírování změnil.')
        finally:
            os.close(child)
    if _signature(os.fstat(fd)) != _signature(before):
        raise Vst3Error('Balík efektu se během kopírování změnil.')
    destination.chmod(0o500)


@contextmanager
def stage_vst3(host, plugin):
    """Yield immutable-to-the-plugin copies and a content signature; never use source paths in the child."""
    host = _validate_path(host)
    plugin = _validate_path(plugin, plugin=True)
    digest = hashlib.sha256(); digest.update(b'newsrs-vst3-snapshot-v1\0')
    stats = {'files': 0, 'entries': 0, 'bytes': 0}
    try:
        parent = vst3_flatpak.snapshot_parent() if vst3_flatpak.in_flatpak() else None
        with (vst3_flatpak.snapshot_lock(parent) if parent is not None else nullcontext()), \
                tempfile.TemporaryDirectory(prefix='newsrs-vst3-snapshot-', dir=parent) as directory:
            root = Path(directory); staged_host = root / 'vst3-host'; staged_plugin = root / plugin.name
            if parent is not None:
                (root / vst3_flatpak.MARKER).touch(mode=0o600, exist_ok=False)
                fd = os.open(root / vst3_flatpak.MANAGED_MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                try:
                    if os.write(fd, secrets.token_hex(16).encode('ascii')) != 32:
                        raise OSError('Incomplete VST3 snapshot marker')
                finally:
                    os.close(fd)
            host_info = host.stat()
            host_fd = os.open(host, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                _part(digest, b'H', b'host')
                _copy_file(host_fd, host_info, staged_host, digest, stats)
                if _signature(host.stat()) != _signature(host_info):
                    raise Vst3Error('Hostitel se během kopírování změnil.')
            finally:
                os.close(host_fd)
            info = plugin.stat(); flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if stat.S_ISDIR(info.st_mode): flags |= os.O_DIRECTORY
            plugin_fd = os.open(plugin, flags)
            try:
                encoded = os.fsencode(plugin.name)
                if stat.S_ISDIR(info.st_mode):
                    _copy_dir(plugin_fd, info, staged_plugin, encoded, digest, stats, 0)
                else:
                    _part(digest, b'F', encoded)
                    _copy_file(plugin_fd, info, staged_plugin, digest, stats)
                if _signature(plugin.stat()) != _signature(info):
                    raise Vst3Error('Balík efektu se během kopírování změnil.')
            finally:
                os.close(plugin_fd)
            yield {'host': staged_host, 'plugin': staged_plugin, 'signature': digest.hexdigest(), **stats}
    except vst3_flatpak.SnapshotBusy:
        raise Vst3Error('Jiné VST3 zpracování nebo úklid právě probíhá.') from None
    except (OSError, ValueError, OverflowError):
        raise Vst3Error('Hostitele nebo balík efektu nelze bezpečně připravit.') from None
