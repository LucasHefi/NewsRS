"""Exercise Windows staged publication using a disposable synthetic database."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile


def main():
    if (sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true'
            or os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted' or len(sys.argv) != 1):
        raise SystemExit('Run only on a disposable GitHub-hosted Windows runner.')
    runner = Path(os.environ['RUNNER_TEMP']).resolve(strict=True)
    from newsrs.db import create_sqlite_engine
    from newsrs.job_queue import JobConflict, JobQueue
    from newsrs.migrate import upgrade_database
    from newsrs.windows_files import create_private_directory, hold_directory
    from newsrs.windows_yue_publication import publish_staged
    from synthetic_restore_fixture import populate
    with tempfile.TemporaryDirectory(prefix='newsrs-windows-publication-', dir=runner) as temporary:
        parent = Path(temporary); data = parent / 'data'
        with hold_directory(parent): create_private_directory(data)
        os.environ['NEWSRS_DATA_DIR'] = str(data)
        upgrade_database(data / 'newsrs.sqlite3')
        fixture = populate(data)
        engine = create_sqlite_engine(data / 'newsrs.sqlite3')
        try:
            queue = JobQueue(engine)
            with closing(sqlite3.connect(data / 'newsrs.sqlite3')) as database:
                token, = database.execute('SELECT lease_token FROM generation_jobs WHERE id=?',
                                          (fixture['running_id'],)).fetchone()
            work = parent / 'work'
            with hold_directory(parent): create_private_directory(work)
            (work / 'song.wav').write_bytes(fixture['audio'])
            artifacts = data / 'music-artifacts'
            final = publish_staged(queue, fixture['running_id'], token, work, artifacts)
            state = queue.get(fixture['running_id'])
            if state.status != 'succeeded' or state.result_id != fixture['running_id'] or final.read_bytes() != fixture['audio']:
                raise RuntimeError('Published job or file differs')
            from fastapi.testclient import TestClient
            from newsrs.main import app
            with TestClient(app) as client:
                response = client.get(f"/api/v1/tracks/{fixture['running_id']}/audio")
                if response.status_code != 200 or response.content != fixture['audio']:
                    raise RuntimeError('Published audio cannot be read through the application')
            lease = queue.claim()
            if not lease or lease.job.id != fixture['queued_id']:
                raise RuntimeError('Expected synthetic queued job')
            collision = artifacts / f'{lease.job.id}.wav'; collision.write_bytes(b'existing')
            try:
                try: publish_staged(queue, lease.job.id, lease.token, work, artifacts)
                except OSError: pass
                else: raise RuntimeError('Existing artifact was overwritten')
                if collision.read_bytes() != b'existing' or queue.get(lease.job.id).status != 'running':
                    raise RuntimeError('Collision changed existing data or job')
            finally:
                collision.unlink()
            queue.cancel(lease.job.id)
            try: publish_staged(queue, lease.job.id, lease.token, work, artifacts)
            except JobConflict: pass
            else: raise RuntimeError('Cancelled job was published')
            if (artifacts / f'{lease.job.id}.wav').exists() or list(artifacts.glob('.*.partial')):
                raise RuntimeError('Failed publication left a result or partial file')
            print(json.dumps({'synthetic_job_published':True, 'audio_read_via_api':True,
                              'existing_file_preserved':True, 'cancelled_job_not_published':True,
                              'failed_partials_removed':True}), flush=True)
        finally:
            engine.dispose()


if __name__ == '__main__': main()
