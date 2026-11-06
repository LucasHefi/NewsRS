"""Guarded Flatpak portal execution for the local text-plugin contract.

Only a private copy of the approved source is exposed to a new sandbox. The
plugin input and output use stdin/stdout; no text is written into the snapshot.
Like the VST3 path this is defense in depth, not a hostile-code security audit.
"""
from contextlib import contextmanager
import asyncio
from hashlib import sha256
import os
from pathlib import Path
import signal
import socket
import stat
import tempfile

try:
    import fcntl
except ImportError:  # Windows cannot run the Flatpak bridge.
    fcntl = None

from newsrs import vst3_flatpak

MARKER = '.newsrs-text-plugin-private-marker'
MAX_CODE = 1024 * 1024
LOCK = '.newsrs-text-plugin-lock'
COORDINATOR = '.newsrs-text-plugin-coordinator'
PARENT_GUARD = vst3_flatpak.PARENT_GUARD
GUARD = r'''
import fcntl, hashlib, os, socket, sys
from pathlib import Path
code, marker = map(Path, sys.argv[1:3])
expected, port, uid, mode = sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), sys.argv[6]
with socket.socket() as probe:
 probe.settimeout(.5)
 connected = probe.connect_ex(('127.0.0.1', port)) == 0
if connected:
 os.write(1,b'NRSTEXT_GUARD_NETWORK');raise SystemExit(97)
safe = (os.getuid()==uid and os.environ.get('HOME')=='/tmp'
        and not any(os.environ.get(k) for k in ('DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS',
            'DBUS_SYSTEM_BUS_ADDRESS','PULSE_SERVER','PIPEWIRE_REMOTE','PIPEWIRE_RUNTIME_DIR'))
        and not any(Path(p).exists() for p in ('/run/dbus/system_bus_socket','/dev/snd','/dev/dri',
            '/dev/nvidia0',f'/run/user/{uid}/bus',f'/run/user/{uid}/doc'))
        and code.is_file() and not marker.exists())
try:
 fd=os.open(code,os.O_WRONLY|os.O_NOFOLLOW);os.close(fd);safe=False
except OSError: pass
for fd in os.listdir('/proc/self/fd'):
 if int(fd)>2:
  try: os.readlink('/proc/self/fd/'+fd);safe=False
  except FileNotFoundError: pass
try:
 source=code.read_bytes()
 safe=safe and 0<len(source)<=1048576 and hashlib.sha256(source).hexdigest()==expected
except OSError: safe=False
if not safe:
 os.write(1,b'NRSTEXT_GUARD_REJECTED');raise SystemExit(97)
if mode != 'run':
 os.write(1,b'NRSTEXT_GUARD_WOULD_RUN');raise SystemExit(98)
fd=os.memfd_create('newsrs-text-plugin',os.MFD_ALLOW_SEALING)
view=memoryview(source)
while view:
 n=os.write(fd,view)
 if n<=0:raise SystemExit(97)
 view=view[n:]
os.lseek(fd,0,os.SEEK_SET)
fcntl.fcntl(fd,fcntl.F_ADD_SEALS,fcntl.F_SEAL_SEAL|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_GROW|fcntl.F_SEAL_WRITE)
os.set_inheritable(fd,True)
os.execv('/usr/bin/prlimit',['/usr/bin/prlimit','--as=536870912','--fsize=8388608','--nofile=64','--core=0','--',
         '/usr/bin/python3','-I','-S','-B','/proc/self/fd/'+str(fd)])
'''


def available():
    return (fcntl is not None and vst3_flatpak.available() and all(os.path.isfile(path) and os.access(path, os.X_OK)
            for path in ('/usr/bin/flatpak-spawn', '/usr/bin/prlimit', '/usr/bin/python3')))


def _lock_file(directory_fd, name):
    fd = os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=directory_fd)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        os.close(fd)
        raise OSError('Unsafe plugin snapshot lock')
    return fd


def _cleanup_abandoned(root_fd):
    """Remove only complete, unlocked snapshots in the private data folder."""
    for name in os.listdir(root_fd):
        if not name.startswith('newsrs-text-plugin-') or '/' in name:
            continue
        directory = lock = None
        try:
            directory = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=root_fd)
            info = os.fstat(directory)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                continue
            # Never create a missing lock in an older or incomplete directory.
            lock = os.open(LOCK, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
            lock_info = os.fstat(lock)
            if not stat.S_ISREG(lock_info.st_mode) or lock_info.st_uid != os.getuid() or lock_info.st_mode & 0o077 or lock_info.st_nlink != 1:
                continue
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if set(os.listdir(directory)) != {LOCK, MARKER, 'plugin.py'}:
                continue
            for item in (MARKER, 'plugin.py'):
                info = os.stat(item, dir_fd=directory, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                    break
            else:
                for item in (MARKER, 'plugin.py', LOCK):
                    os.unlink(item, dir_fd=directory)
                os.rmdir(name, dir_fd=root_fd)
        except (OSError, ValueError):
            # A concurrently changed or unrecognized directory is left alone.
            continue
        finally:
            if lock is not None: os.close(lock)
            if directory is not None: os.close(directory)


@contextmanager
def snapshot(code: bytes):
    if not isinstance(code, bytes) or not 0 < len(code) <= MAX_CODE:
        raise ValueError('invalid plugin source')
    if fcntl is None:
        raise OSError('Flatpak plugin locking unavailable')
    root = vst3_flatpak.snapshot_parent()
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    coordinator = None
    try:
        coordinator = _lock_file(root_fd, COORDINATOR)
        fcntl.flock(coordinator, fcntl.LOCK_EX)
        _cleanup_abandoned(root_fd)
        with tempfile.TemporaryDirectory(prefix='newsrs-text-plugin-', dir=root) as directory:
            folder_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                lock = _lock_file(folder_fd, LOCK)
            finally:
                os.close(folder_fd)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX)
                fcntl.flock(coordinator, fcntl.LOCK_UN)
                yield from _write_snapshot(directory, code)
            finally:
                os.close(lock)
    finally:
        if coordinator is not None: os.close(coordinator)
        os.close(root_fd)


def _write_snapshot(directory, code):
    folder = Path(directory); source = folder / 'plugin.py'; marker = folder / MARKER
    fd = os.open(source, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(code)
        while view:
            n = os.write(fd, view)
            if n <= 0: raise OSError('short plugin write')
            view = view[n:]
        os.fchmod(fd, 0o400)
    finally:
        os.close(fd)
    marker.touch(mode=0o600, exist_ok=False)
    yield source, marker, sha256(code).hexdigest()


def command(source: Path, marker: Path, digest: str, port: int, *, control: str | None = None):
    if not available() or source.parent != marker.parent or marker.name != MARKER:
        raise OSError('Flatpak plugin portal unavailable')
    if control not in (None, 'marker', 'network'):
        raise ValueError('invalid isolation control')
    args = ['/usr/bin/flatpak-spawn', '--sandbox', '--no-network', '--watch-bus', '--directory=/tmp',
            '--sandbox-expose-path-ro=' + str(source)]
    marker_for_guard = marker
    if control == 'marker': args.append('--sandbox-expose-path-ro=' + str(marker))
    if control == 'network':
        args.remove('--sandbox'); args.remove('--no-network')
        marker_for_guard = marker.with_name(MARKER + '-absent')
    args += ['/usr/bin/env', '-i', 'HOME=/tmp', 'PATH=/usr/bin:/bin', 'LANG=C.UTF-8',
             '/usr/bin/python3', '-I', '-S', '-c', GUARD, str(source), str(marker_for_guard), digest,
             str(port), str(os.getuid()), 'run' if control is None else 'check']
    return [os.sys.executable, '-I', '-S', '-c', PARENT_GUARD, str(os.getpid()), *args]


async def stop(process):
    if process.returncode is None:
        try: os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError: pass
        # Do not abandon a child or release its temporary files while its
        # asynchronous wait is interrupted by repeated cancellation.
        waiting = asyncio.create_task(process.wait())
        cancelled = False
        while True:
            try:
                await asyncio.shield(waiting)
                break
            except asyncio.CancelledError:
                if waiting.cancelled():
                    raise
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError


async def negative_controls(source: Path, marker: Path, digest: str, port: int):
    for kind, expected in (('marker', b'NRSTEXT_GUARD_REJECTED'), ('network', b'NRSTEXT_GUARD_NETWORK')):
        process = await asyncio.create_subprocess_exec(*command(source, marker, digest, port, control=kind),
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
        try:
            output, _ = await asyncio.wait_for(process.communicate(), timeout=15)
            if process.returncode != 97 or output != expected:
                return False
        finally:
            await stop(process)
    return True


def sentinel():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(('127.0.0.1', 0)); sock.listen(4)
        return sock
    except Exception:
        sock.close()
        raise
