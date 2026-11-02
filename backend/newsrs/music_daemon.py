"""One bounded music worker process; invoked only after explicit enqueue."""
import fcntl
import os
from pathlib import Path
import stat
import sys

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs.job_queue import JobQueue
from newsrs.model_catalog import license_acknowledged
from newsrs.music_runtime import selected_runtime
from newsrs.music_supervisor import run_one
from sqlalchemy.orm import Session


def main() -> int:
    database = default_database_path()
    if not database.is_file():
        return 2
    root = database.parent.resolve(strict=True)
    runtime = selected_runtime()
    if runtime is None:
        return 2
    fd = os.open(root / '.music-worker.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return 2
        fcntl.flock(fd, fcntl.LOCK_EX)
        engine = create_sqlite_engine(database)
        try:
            with Session(engine) as session:
                if not license_acknowledged(session):
                    return 2
            queue = JobQueue(engine)
            queue.recover_expired()
            outcome = run_one(queue, runtime, root, worker_lock_fd=fd)
            return 0 if outcome.status in {'idle', 'succeeded', 'cancelled', 'failed'} else 1
        finally:
            engine.dispose()
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        # No source text, absolute paths, or upstream logs on stderr.
        print('Hudební pracovní proces nelze spustit.', file=sys.stderr)
        sys.exit(1)
