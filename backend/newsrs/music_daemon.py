"""One bounded music worker process; invoked only after explicit enqueue."""
import fcntl
import argparse
import os
from pathlib import Path
import stat
import sys

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs import acestep_catalog, acestep_worker
from newsrs.job_queue import JobQueue
from newsrs.model_catalog import license_acknowledged
from newsrs.model_catalog import MODEL_IDS
from newsrs.models import GenerationJob
from newsrs.music_runtime import selected_runtime
from newsrs.music_supervisor import run_one
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session


def main() -> int:
    database = default_database_path()
    if not database.is_file():
        return 2
    root = database.parent.resolve(strict=True)
    fd = os.open(root / '.music-worker.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return 2
        fcntl.flock(fd, fcntl.LOCK_EX)
        engine = create_sqlite_engine(database)
        try:
            queue = JobQueue(engine)
            queue.recover_expired()
            with Session(engine) as session:
                model = session.scalar(select(GenerationJob.model).where(GenerationJob.status == 'queued',
                    or_(and_(GenerationJob.engine.in_(['yue2', 'yue2_len']), GenerationJob.model.in_(MODEL_IDS)),
                        and_(GenerationJob.engine == 'acestep', GenerationJob.model == acestep_worker.MODEL_ID)))
                    .order_by(GenerationJob.created_at, GenerationJob.id).limit(1))
                if model is not None and not (acestep_catalog.license_acknowledged(session) if model == acestep_worker.MODEL_ID else license_acknowledged(session)):
                    return 2
            if model is None:
                return 0
            runtime = (acestep_catalog.selected_runtime() if model == acestep_worker.MODEL_ID else
                       selected_runtime() if model == 'yue2-3b-q8_0' else selected_runtime(model))
            if runtime is None or runtime.model_id != model:
                return 2
            outcome = run_one(queue, runtime, root, worker_lock_fd=fd)
            return 0 if outcome.status in {'idle', 'succeeded', 'cancelled', 'failed'} else 1
        finally:
            engine.dispose()
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        parser = argparse.ArgumentParser(description='Interní pracovní proces hudební fronty.')
        parser.add_argument('--parent-pid', type=int, help=argparse.SUPPRESS)
        args = parser.parse_args()
        if args.parent_pid is not None:
            from newsrs.parent_death import stop_when_parent_exits
            stop_when_parent_exits(args.parent_pid)
        sys.exit(main())
    except Exception:
        # No source text, absolute paths, or upstream logs on stderr.
        print('Hudební pracovní proces nelze spustit.', file=sys.stderr)
        sys.exit(1)
