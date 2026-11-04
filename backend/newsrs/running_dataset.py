"""Best-effort handoff of a running desktop's data directory on Linux.

The held file lock distinguishes a live publisher from a record left by a
crash. This coordinates cooperating processes; it does not authenticate a
process running as the same user. A launcher must still handle the publisher
stopping or switching datasets after the handoff.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

from newsrs.dataset_selection import DatasetSelectionError, _private_directory, _valid_relative, _verify_dataset

RECORD = '.newsrs-running-dataset.json'
MAX_RECORD = 4096


def _publish(base: Path, active: Path) -> int:
    import fcntl

    _private_directory(base)
    relative = active.relative_to(base).as_posix()
    relative = '' if relative == '.' else relative
    if not _valid_relative(relative) or _verify_dataset(base, relative) != active:
        raise DatasetSelectionError('Aktivní datovou složku nelze ověřit.')
    data = json.dumps({'version': 1, 'relative': relative}, separators=(',', ':')).encode('ascii')
    if len(data) > MAX_RECORD:
        raise DatasetSelectionError('Záznam aktivních dat je příliš dlouhý.')
    fd, name = tempfile.mkstemp(prefix='.newsrs-running-', dir=base)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with os.fdopen(fd, 'wb', closefd=False) as output:
            output.write(data)
            output.flush()
        os.replace(name, base / RECORD)
        return fd
    except BaseException:
        os.close(fd)
        raise
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass


@contextmanager
def publish_running_dataset(base: Path, active: Path):
    """Publish while the desktop is alive; failure leaves manual selection."""
    if not sys.platform.startswith('linux'):
        yield False
        return
    try:
        fd = _publish(base.absolute(), active.absolute())
    except (OSError, ValueError, DatasetSelectionError):
        yield False
        return
    try:
        yield True
    finally:
        os.close(fd)


def running_dataset(base: Path) -> Path | None:
    """Return a validated active dataset only while its publisher holds a lock."""
    if not sys.platform.startswith('linux'):
        return None
    import fcntl

    fd = None
    try:
        base = base.absolute()
        _private_directory(base)
        fd = os.open(base / RECORD, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                or info.st_nlink != 1 or not 0 < info.st_size <= MAX_RECORD):
            return None

        def publisher_alive():
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False

        if not publisher_alive():
            return None
        raw = os.read(fd, MAX_RECORD + 1)
        if len(raw) != info.st_size:
            return None
        data = json.loads(raw)
        if (not isinstance(data, dict) or set(data) != {'version', 'relative'}
                or type(data['version']) is not int or data['version'] != 1
                or not _valid_relative(data['relative'])):
            return None
        active = _verify_dataset(base, data['relative'])
        current = (base / RECORD).lstat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino) or not publisher_alive():
            return None
        return active
    except (OSError, ValueError, TypeError, RecursionError, DatasetSelectionError):
        return None
    finally:
        if fd is not None:
            os.close(fd)
