"""One bounded music worker process; invoked only after explicit enqueue."""
import fcntl
import argparse
import os
from pathlib import Path
import stat
import sys
import time
import math
from hashlib import sha256
import re
from uuid import UUID

from newsrs.db import create_sqlite_engine, default_database_path
from newsrs import acestep_catalog, acestep_worker
from newsrs.job_queue import JobQueue
from newsrs.model_catalog import license_acknowledged
from newsrs.model_catalog import MODEL_IDS
from newsrs.models import GenerationJob, GenerationJobEvent, MusicModelPreference
from newsrs.music_runtime import selected_runtime
from newsrs.music_supervisor import run_one
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session


def main(target_job: str | None = None, expected_sequence: int | None = None, not_after: float | None = None, expected_preference_revision: int | None = None, expected_ace_root: str | None = None) -> int:
    targeted=target_job is not None or expected_sequence is not None or not_after is not None or expected_preference_revision is not None or expected_ace_root is not None
    if targeted:
        try:
            if str(UUID(target_job))!=target_job or type(expected_sequence) is not int or not 1<=expected_sequence<2**31 or type(not_after) not in (float,int) or not math.isfinite(not_after):return 2
        except (ValueError,TypeError,AttributeError):return 2
        if time.time()>=not_after:return 0
    database = default_database_path()
    if not database.is_file():
        return 2
    root = database.parent.resolve(strict=True)
    fd = os.open(root / '.music-worker.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            return 2
        try:fcntl.flock(fd, fcntl.LOCK_EX | (fcntl.LOCK_NB if targeted else 0))
        except BlockingIOError:return 0
        engine = create_sqlite_engine(database)
        try:
            queue = JobQueue(engine)
            if not targeted:queue.recover_expired()
            with Session(engine) as session:
                query=select(GenerationJob).where(GenerationJob.status == 'queued',
                    or_(and_(GenerationJob.engine.in_(['yue2', 'yue2_len']), GenerationJob.model.in_(MODEL_IDS)),
                        and_(GenerationJob.engine == 'acestep', GenerationJob.model == acestep_worker.MODEL_ID)))
                if targeted:query=query.where(GenerationJob.id==target_job)
                job=session.scalar(query.order_by(GenerationJob.created_at,GenerationJob.id).limit(1))
                if targeted and job is not None:
                    seq=session.scalar(select(func.max(GenerationJobEvent.sequence)).where(GenerationJobEvent.job_id==job.id))
                    if seq!=expected_sequence or time.time()>=not_after:return 0
                model=job.model if job else None
                if targeted and model in MODEL_IDS:
                    preference=session.get(MusicModelPreference,'main')
                    if expected_ace_root is not None or type(expected_preference_revision) is not int or preference is None or preference.revision!=expected_preference_revision:return 0
                if targeted and model==acestep_worker.MODEL_ID and (expected_preference_revision is not None or not isinstance(expected_ace_root,str) or re.fullmatch(r'[0-9a-f]{64}',expected_ace_root) is None):return 2
                if model is not None and not (acestep_catalog.license_acknowledged(session) if model == acestep_worker.MODEL_ID else license_acknowledged(session)):
                    return 2
            if model is None:
                return 0
            runtime = (acestep_catalog.selected_runtime() if model == acestep_worker.MODEL_ID else
                       selected_runtime() if model == 'yue2-3b-q8_0' else selected_runtime(model))
            if runtime is None or runtime.model_id != model:
                return 2
            if targeted and model==acestep_worker.MODEL_ID and sha256(str(runtime.root).encode('utf-8')).hexdigest()!=expected_ace_root:return 0
            target={'target_job':target_job,'expected_sequence':expected_sequence,'not_after':not_after,'expected_preference_revision':expected_preference_revision} if targeted else {}
            outcome = run_one(queue, runtime, root, worker_lock_fd=fd, **target)
            return 0 if outcome.status in {'idle', 'succeeded', 'cancelled', 'failed'} else 1
        finally:
            engine.dispose()
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        parser = argparse.ArgumentParser(description='Interní pracovní proces hudební fronty.')
        parser.add_argument('--parent-pid', type=int, help=argparse.SUPPRESS)
        parser.add_argument('--target-job', help=argparse.SUPPRESS)
        parser.add_argument('--expected-sequence', type=int, help=argparse.SUPPRESS)
        parser.add_argument('--not-after', type=float, help=argparse.SUPPRESS)
        parser.add_argument('--expected-preference-revision', type=int, help=argparse.SUPPRESS)
        parser.add_argument('--expected-ace-root', help=argparse.SUPPRESS)
        args = parser.parse_args()
        if args.parent_pid is not None:
            from newsrs.parent_death import stop_when_parent_exits
            stop_when_parent_exits(args.parent_pid)
        sys.exit(main(args.target_job,args.expected_sequence,args.not_after,args.expected_preference_revision,args.expected_ace_root))
    except Exception:
        # No source text, absolute paths, or upstream logs on stderr.
        print('Hudební pracovní proces nelze spustit.', file=sys.stderr)
        sys.exit(1)
