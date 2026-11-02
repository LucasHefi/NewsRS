"""Conservatively mark expired work only while no music worker owns the lock."""
import os
import logging
import stat
import sys
from threading import Event, Thread

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.job_queue import JobQueue

logger = logging.getLogger(__name__)


def recover_if_idle() -> int:
    if not sys.platform.startswith("linux"):
        return 0
    import fcntl
    database = default_database_path()
    if not database.is_file():
        return 0
    fd = os.open(database.parent / '.music-worker.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return 0
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        engine = create_sqlite_engine(database)
        try:
            return JobQueue(engine).recover_expired()
        finally:
            engine.dispose()
    finally:
        os.close(fd)


def start_recovery() -> tuple[Event, Thread]:
    stop = Event()
    def run():
        while not stop.is_set():
            try:
                recover_if_idle()
            except Exception:
                # Recovery is conservative; never retry or execute jobs here.
                logger.exception("Could not reconcile expired music jobs")
            stop.wait(10)
    thread = Thread(target=run, name="newsrs-music-recovery", daemon=True)
    thread.start()
    return stop, thread
