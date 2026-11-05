"""Experimental Windows publication of a validated staged music result.

This is not connected to the public worker lifecycle. An uncertain database
commit deliberately retains the file for later reconciliation.
"""
import hashlib
import os
from pathlib import Path
import sys
import time
from uuid import UUID

from newsrs.job_queue import JobConflict
from newsrs.windows_yue_output import verified_output


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def publish_staged(queue, job_id: str, token: str, work: Path, artifacts: Path):
    """Copy a verified WAV, atomically publish without replacement, finish job."""
    if sys.platform != 'win32':
        raise OSError('Windows publikování není dostupné.')
    if not _uuid(job_id) or not _uuid(token):
        raise ValueError('Neplatná identita hudební úlohy.')
    artifacts = Path(artifacts)
    if not artifacts.is_absolute() or '..' in artifacts.parts:
        raise ValueError('Neplatná složka skladeb.')
    from newsrs.windows_files import (create_new_regular_file, delete_open_file_on_close, flush_directory,
                                      hold_directory_tree, rename_open_file_no_replace, require_private_directory_acl)
    partial = artifacts / f'.{job_id}.{token}.partial'
    final = artifacts / f'{job_id}.wav'
    with hold_directory_tree(Path(artifacts.anchor), artifacts):
        require_private_directory_acl(artifacts)
        with verified_output(work) as (source_fd, observed):
            fd = create_new_regular_file(partial, for_rename=True)
            remove = True
            try:
                digest = hashlib.sha256(); copied = 0; last_beat = time.monotonic()
                with os.fdopen(fd, 'wb', closefd=False) as output:
                    while block := os.read(source_fd, 1024 * 1024):
                        copied += len(block)
                        if copied > observed['bytes']:
                            raise ValueError('Výstup se během kopírování změnil.')
                        output.write(block); digest.update(block)
                        if time.monotonic() - last_beat >= 5:
                            if queue.heartbeat(job_id, token): raise JobConflict('Storno bylo požadováno.')
                            last_beat = time.monotonic()
                    output.flush(); os.fsync(output.fileno())
                if copied != observed['bytes'] or digest.hexdigest() != observed['sha256']:
                    raise ValueError('Výstup se během kopírování změnil.')
                if queue.heartbeat(job_id, token): raise JobConflict('Storno bylo požadováno.')
                rename_open_file_no_replace(fd, final)
                flush_directory(artifacts)
                metadata = {key: observed[key] for key in ('bytes', 'frames', 'sample_rate', 'channels', 'sample_width')}
                try:
                    queue.finish_artifact(job_id, token, observed['sha256'], metadata)
                except Exception:
                    # A failed status read cannot establish whether commit occurred.
                    remove = False
                    try: current = queue.get(job_id)
                    except Exception: raise
                    if current.status != 'succeeded' or current.result_id != job_id:
                        remove = True
                    raise
                remove = False
                return final
            finally:
                try:
                    if remove:
                        delete_open_file_on_close(fd)
                finally:
                    os.close(fd)
