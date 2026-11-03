"""Provenance for explicit one-child retries of completed music jobs."""
STATEMENTS = (
    '''ALTER TABLE generation_jobs ADD COLUMN retry_of_job_id VARCHAR(36)
       REFERENCES generation_jobs(id)
       CHECK (retry_of_job_id IS NULL OR retry_of_job_id != id)''',
    '''CREATE UNIQUE INDEX uq_generation_jobs_retry_of
       ON generation_jobs (retry_of_job_id)''',
)
