"""Inspect and hold a staged Windows YuE2 result for a future publisher.

This does not publish, approve, or establish the origin of a song.
"""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import sys

from newsrs.yue_worker import WorkerError, inspect_wav_fd


class OutputError(Exception):
    pass


@contextmanager
def verified_output(work: Path):
    """Hold a private work directory and valid single-link stereo PCM WAV.

    The handle remains open without write or delete sharing while in use.
    The caller must copy from that handle and separately publish atomically.
    """
    if sys.platform != 'win32':
        raise OutputError('Kontrola výstupu je dostupná pouze ve Windows.')
    work = Path(work)
    if not work.is_absolute() or '..' in work.parts:
        raise OutputError('Neplatná pracovní složka.')
    from newsrs.windows_files import hold_directory_tree, open_existing_regular_file, require_private_directory_acl
    with hold_directory_tree(Path(work.anchor), work):
        require_private_directory_acl(work)
        try:
            fd = open_existing_regular_file(work / 'song.wav')
        except OSError:
            raise OutputError('Výstupní soubor není bezpečně dostupný.') from None
        try:
            try:
                before = os.fstat(fd)
                metadata = inspect_wav_fd(fd)
                os.lseek(fd, 0, os.SEEK_SET)
                digest = hashlib.sha256(); size = 0
                while block := os.read(fd, 1024 * 1024):
                    size += len(block); digest.update(block)
                after = os.fstat(fd)
                signature = lambda item: (item.st_dev, item.st_ino, item.st_size,
                                          item.st_mtime_ns, item.st_ctime_ns, item.st_nlink)
                if signature(before) != signature(after) or size != metadata['bytes']:
                    raise OutputError('Výstup se během kontroly změnil.')
                os.lseek(fd, 0, os.SEEK_SET)
            except (OSError, ValueError, WorkerError):
                raise OutputError('Výstup není platný nebo jej nelze ověřit.') from None
            yield fd, {**metadata, 'sha256':digest.hexdigest()}
        finally:
            os.close(fd)
