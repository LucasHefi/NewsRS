"""Launch a restricted VST3 child through the Flatpak portal on Linux."""
import os
from contextlib import contextmanager
from pathlib import Path
import stat
import sys
from urllib.parse import unquote

from newsrs.db import default_database_path

MARKER = '.newsrs-vst3-isolation-marker'
MANAGED_MARKER = '.newsrs-vst3-managed-v2'
REGISTRY_LOCK = '.newsrs-vst3-snapshots.lock'


class SnapshotBusy(Exception):
    pass


@contextmanager
def snapshot_lock(root):
    """Coordinate Flatpak snapshots and cleanup across backend processes."""
    import fcntl
    fd = os.open(root / REGISTRY_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise OSError('Unsafe VST3 snapshot lock')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SnapshotBusy('VST3 operation is already running') from None
        yield
    finally:
        os.close(fd)

PARENT_GUARD = r'''
import ctypes, os, signal, sys
parent = int(sys.argv[1])
libc = ctypes.CDLL(None, use_errno=True)
if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != parent:
 raise SystemExit(98)
os.execv(sys.argv[2], sys.argv[2:])
'''

GUARD = r'''
import os, socket, sys
from pathlib import Path
host, plugin, leak = map(Path, sys.argv[1:4])
operation, port, uid = sys.argv[4], int(sys.argv[5]), int(sys.argv[6])
with socket.socket() as probe:
 probe.settimeout(.5)
 connected = probe.connect_ex(('127.0.0.1', port)) == 0
if connected:
 os.write(1,b'NRSV3_GUARD_NETWORK')
 raise SystemExit(97)
safe = (os.getuid()==uid and os.environ.get('HOME')=='/tmp'
        and not any(os.environ.get(k) for k in ('DISPLAY','WAYLAND_DISPLAY','DBUS_SESSION_BUS_ADDRESS',
            'DBUS_SYSTEM_BUS_ADDRESS','PULSE_SERVER','PIPEWIRE_REMOTE','PIPEWIRE_RUNTIME_DIR'))
        and not any(Path(p).exists() for p in ('/run/dbus/system_bus_socket','/dev/snd','/dev/dri',
            '/dev/nvidia0',f'/run/user/{uid}/bus',f'/run/user/{uid}/doc'))
        and host.is_file() and plugin.exists() and not leak.exists())
for path in (host, plugin / 'newsrs-vst3-write-check' if plugin.is_dir() else plugin):
 try:
  if path == host or not plugin.is_dir(): fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW)
  else: fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
  os.close(fd)
  if path != host and plugin.is_dir(): path.unlink()
  safe=False
 except OSError: pass
for fd in os.listdir('/proc/self/fd'):
 if int(fd)>2:
  try: os.readlink('/proc/self/fd/'+fd);safe=False
  except FileNotFoundError: pass
if not safe:
 os.write(1,b'NRSV3_GUARD_REJECTED')
 raise SystemExit(97)
os.execv(str(host),[str(host),str(plugin),operation])
'''


def in_flatpak():
    return Path('/.flatpak-info').is_file()


def available():
    if not in_flatpak() or not Path('/usr/bin/flatpak-spawn').is_file():
        return False
    # Flatpak can leave the address in the environment when the bus itself is
    # deliberately unavailable; do not report support from that string alone.
    for address in os.environ.get('DBUS_SESSION_BUS_ADDRESS', '').split(';'):
        if address.startswith('unix:path='):
            path = unquote(address[len('unix:path='):].split(',', 1)[0])
            try:
                if path.startswith('/') and Path(path).is_socket():
                    return True
            except (OSError, ValueError):
                continue
    return False


def snapshot_parent():
    """Use host-visible private app data, not Flatpak's private /tmp mount."""
    root = default_database_path().parent
    if not root.is_absolute():
        raise OSError('Flatpak data directory must be absolute')
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        named = root.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or (info.st_dev, info.st_ino) != (named.st_dev, named.st_ino)):
            raise OSError('Unsafe Flatpak data directory')
    finally:
        os.close(fd)
    return root


def command(host, plugin, operation, *, test_port, leak=None, share_network=False):
    """Construct a portal command which fails closed if isolation is missing."""
    if not available() or host.parent != plugin.parent:
        raise OSError('Flatpak VST3 portal unavailable or invalid snapshot')
    marker = host.parent / MARKER
    info = marker.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        raise OSError('Unsafe isolation marker')
    if leak is not None and leak != marker:
        raise OSError('Invalid isolation control')
    args = ['/usr/bin/flatpak-spawn', '--sandbox', '--no-network', '--watch-bus', '--directory=/tmp',
            '--sandbox-expose-path-ro=' + str(host), '--sandbox-expose-path-ro=' + str(plugin)]
    if leak is not None:
        args.append('--sandbox-expose-path-ro=' + str(marker))
    guard_marker = marker
    if share_network:
        # The negative control uses only our trusted guard before any plugin is
        # loaded; prove the loopback listener is reachable without the sandbox.
        args.remove('--sandbox'); args.remove('--no-network')
        guard_marker = marker.with_name(MARKER + '-absent')
    args += ['/usr/bin/env','-i','HOME=/tmp','PATH=/usr/bin:/bin','LANG=C.UTF-8',
             '/usr/bin/python3','-I','-S','-c',GUARD,
             str(host),str(plugin),str(guard_marker),operation,str(test_port),str(os.getuid())]
    # The portal watches flatpak-spawn's bus connection, not the NewsRS
    # process. Ensure the portal client itself dies even on a hard parent crash.
    return [sys.executable, '-I', '-S', '-c', PARENT_GUARD, str(os.getpid()), *args]
